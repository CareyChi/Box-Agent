"""Both interactive CLI adapters use durable checkpoints in a real process."""

import json
import subprocess
import sys

import pytest
import yaml

from box_agent.session_control import SessionService
from tests.test_cli_experience_process import terminal_process


INTERACTIVE_DRIVER = r'''
import asyncio
from pathlib import Path
import sys
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from box_agent import cli
from box_agent.agent_session import AgentSession
from box_agent.cli_commands import CommandController, SessionSwitch

class PlainOutput(DummyOutput):
    def write(self, data):
        sys.__stdout__.write(data)
        sys.__stdout__.flush()
    write_raw = write

workspace, config, adapter, mode = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
opened = {}
real_open = AgentSession.open.__func__

async def observe_open(cls, **kwargs):
    session = await real_open(cls, **kwargs)
    opened['session'] = session
    return session

AgentSession.open = classmethod(observe_open)

async def until(predicate):
    async def wait():
        while not predicate():
            await asyncio.sleep(0.02)
    await asyncio.wait_for(wait(), 12)

async def exercise(pipe):
    restore_done = asyncio.Event()
    restore_command = '/rewind ' + mode
    real_dispatch = CommandController.dispatch

    async def observe_dispatch(controller, text):
        outcome = await real_dispatch(controller, text)
        if text == restore_command:
            restore_done.set()
        return outcome

    CommandController.dispatch = observe_dispatch
    options = {'agent': 'original', 'permission_mode': 'full', 'theme': 'plain'} if adapter == 'modern' else None
    async def run():
        try:
            return await cli.run_agent(
                workspace, task=None, sandbox_mode=False, verify_api=False,
                session_id='checkpoint-' + adapter, config_file=config,
                cli_options=options, goal_autopilot_enabled=False,
            )
        except SessionSwitch as switch:
            assert mode == 'default' and switch.session_id == 'checkpoint-' + adapter
            opened['switch'] = switch
            return 0
    application = asyncio.create_task(run())

    async def drive():
        await until(lambda: 'session' in opened)
        session = opened['session']
        assert session.plugin_session.context.options.code_checkpoints is True
        assert session.code_checkpoints is session.agent.code_checkpoints
        previous_run = session.run_handle
        pipe.send_text('CHECKPOINT_INTERACTIVE_WRITE\r')
        target = workspace / 'managed.txt'
        await until(lambda: session.run_handle is not previous_run and
                    not session.turn_active and not session.run_handle.is_active)
        assert target.read_bytes() == b'after'
        checkpoint, = (await session.code_checkpoints.list())['checkpoints']
        assert checkpoint['state'] == 'ready', checkpoint
        pipe.send_text('/rewind list\r')
        pipe.send_text(('/rewind' if mode == 'default' else '/rewind ' + mode) + '\r')
        if mode == 'default':
            await until(lambda: 'switch' in opened)
            assert target.read_bytes() == b'after'
        else:
            # Do not open the target while Windows is replacing it.
            await asyncio.wait_for(restore_done.wait(), 12)
            assert target.read_bytes() == b'before'
            pipe.send_text('/exit\r')

    driver = asyncio.create_task(drive())
    try:
        done, pending = await asyncio.wait((application, driver), timeout=25,
                                           return_when=asyncio.FIRST_EXCEPTION)
        for task in (driver, application):
            if task in done:
                task.result()
        if pending:
            raise TimeoutError('interactive checkpoint fixture did not finish')
        assert application.result() == 0
    finally:
        pipe.close()
        for task in (driver, application):
            if not task.done():
                task.cancel()
        await asyncio.gather(driver, application, return_exceptions=True)

with create_pipe_input() as pipe:
    with create_app_session(input=pipe, output=PlainOutput()):
        asyncio.run(exercise(pipe))
'''


@pytest.mark.parametrize("adapter,mode", [("modern", "both"), ("legacy", "code"), ("modern", "default")])
def test_real_interactive_cli_captures_and_rewinds_files(terminal_process, adapter, mode):
    case = terminal_process
    config = yaml.safe_load(case["config"].read_text(encoding="utf-8"))
    config["agent"].update(tool_interface_version=1, goal_autopilot_enabled=False)
    config["tools"].update(enable_file_tools=True, allow_full_access=True)
    case["config"].write_text(yaml.safe_dump(config), encoding="utf-8")
    (case["workspace"] / "managed.txt").write_bytes(b"before")
    case["behavior"]["tool"] = {"name": "write_file", "arguments": {"path": "managed.txt", "content": "after"}}
    result = subprocess.run(
        [sys.executable, "-c", INTERACTIVE_DRIVER, str(case["workspace"]), str(case["config"]), adapter, mode],
        cwd=case["cwd"], env=case["env"] | {"PYTHONUTF8": "1"},
        input="", capture_output=True, text=True, encoding="utf-8", timeout=35,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert '"checkpoints"' in result.stdout
    if mode == "default":
        assert "Conversation rewound; workspace files are unchanged" in result.stdout
    else:
        assert '"state": "restored"' in result.stdout
        assert '"mode": "' + mode + '"' in result.stdout
    assert (case["workspace"] / "managed.txt").read_bytes() == (b"after" if mode == "default" else b"before")
    assert len(case["requests"]) == 2
    service = SessionService(case["home"] / "sessions")
    log = service.open("checkpoint-" + adapter, cwd=case["workspace"])
    try:
        users = [message for message in log.replay().messages if message.role == "user" and message.source != "runtime"]
        if mode in {"both", "default"}:
            assert users == []
        else:
            assert any("CHECKPOINT_INTERACTIVE_WRITE" in str(message.content) for message in users)
            assert any("restor" in str(message.content).lower() for message in log.replay().messages
                       if message.source == "runtime")
    finally:
        log.close()


def test_real_headless_cli_keeps_code_capture_disabled(terminal_process):
    case = terminal_process
    config = yaml.safe_load(case["config"].read_text(encoding="utf-8"))
    config["agent"].update(tool_interface_version=1, goal_autopilot_enabled=False)
    config["tools"].update(enable_file_tools=True, allow_full_access=True)
    case["config"].write_text(yaml.safe_dump(config), encoding="utf-8")
    case["behavior"]["tool"] = {"name": "write_file", "arguments": {"path": "headless.txt", "content": "written"}}
    result = case["run"]("--session-id", "headless-checkpoint", "--agent", "original",
                         "--permission-mode", "full", "-p", "Write the headless file",
                         "--output-format", "json", input="")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["completed"]
    assert (case["workspace"] / "headless.txt").read_bytes() == b"written"
    service = SessionService(case["home"] / "sessions")
    log = service.open("headless-checkpoint", cwd=case["workspace"])
    try:
        assert not (log.path.parent / "code-checkpoints").exists()
    finally:
        log.close()
