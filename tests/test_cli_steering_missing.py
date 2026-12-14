from __future__ import annotations

import asyncio
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from prompt_toolkit import patch_stdout
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from box_agent import cli, cli_input
from box_agent.tools.skill_scratch import SessionSkillScratch


@pytest.fixture
def steering_workspace(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    home = tmp_path / "state"
    home.mkdir()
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
    scratch = SessionSkillScratch(workspace)
    monkeypatch.setattr(cli, "add_workspace_tools", lambda *args, **kwargs: scratch)
    monkeypatch.setattr(sys, "argv", [
        "box-agent", "--config", str(config), "--workspace", str(workspace),
        "--no-verify-api", "--no-sandbox",
    ])
    return workspace, scratch


@pytest.mark.parametrize("failure, error_text", [
    ("missing", "guidance.txt"),
    ("denied", "guidance access denied"),
    ("outside", "File references must be inside the current workspace"),
])
def test_steering_file_error_keeps_the_active_run(steering_workspace, monkeypatch, capsys,
                                                  failure, error_text):
    workspace, scratch = steering_workspace
    guidance = workspace / "guidance.txt"
    guidance.write_text("fixture guidance", encoding="utf-8")
    (workspace.parent / "outside.txt").write_text("outside", encoding="utf-8")
    started = asyncio.Event()
    stopped = asyncio.Event()
    next_started = asyncio.Event()
    after_stop_started = asyncio.Event()
    turns = []
    controls = []
    stops = []
    cleanups = []
    deny_guidance = False
    original_resolve = Path.resolve
    terminal_class = cli_input.TerminalInput
    invalid_reference = "../outside.txt" if failure == "outside" else guidance.name
    # 空格结束文件联想，再用 Enter 提交完整的文件引用。
    inputs = ["first request", f"/steer @{invalid_reference} ", f"/steer @{guidance.name} ",
              "next request", "/stop", "after stop", "/exit"]

    def resolve(path, strict=False):
        if deny_guidance and strict and path == guidance:
            raise PermissionError("guidance access denied")
        return original_resolve(path, strict=strict)

    class ScriptedTerminal(terminal_class):
        def __init__(self, **kwargs):
            super().__init__(**kwargs, input=pipe, output=DummyOutput())
            self.input_index = 0

        async def read(self, **kwargs):
            nonlocal deny_guidance
            if self.input_index == 1:
                await asyncio.wait_for(started.wait(), 5)
                if failure == "missing":
                    guidance.unlink()
                deny_guidance = failure == "denied"
            elif self.input_index == 2:
                assert self._busy
                indicator = "".join(text for _, text in self._indicator_fragments())
                assert indicator.split("…", 1)[0][2:] in {
                    "Thinking", "Working", "Pondering", "Crafting", "Computing",
                    "Brewing", "Cultivating", "Deliberating", "Mulling", "Tinkering",
                }
                assert "… (" in indicator and "esc to interrupt" not in indicator
                assert "esc to interrupt" in "".join(text for _, text in self._footer_fragments())
                if failure == "missing":
                    guidance.write_text("fixture guidance", encoding="utf-8")
                deny_guidance = False
            elif self.input_index == 4:
                assert "".join(text for _, text in self._queued_fragments()).splitlines() == [
                    "❯ next request", "  ⎿  Queued · ctrl+x ctrl+s to send now",
                ]
            elif self.input_index == 5:
                await asyncio.wait_for(next_started.wait(), 5)
            elif self.input_index == 6:
                await asyncio.wait_for(after_stop_started.wait(), 5)

            pipe.send_text(inputs[self.input_index] + "\r")
            submitted = await asyncio.wait_for(super().read(**kwargs), 5)
            self.input_index += 1
            return submitted

        async def finish_read(self, task):
            submitted = await super().finish_read(task)
            if stopped.is_set() and not cleanups:
                assert submitted is None
                return "/steer @teardown.txt"
            return submitted

    async def record_turn(session, *, user_message, **kwargs):
        turns.append(user_message)
        if user_message == "first request":
            original_handle = session.run_handle

            async def send(command):
                controls.append(command)

            async def cancel():
                stops.append(session.run_handle)
                stopped.set()

            handle = SimpleNamespace(is_active=True, send=send, cancel=cancel)
            session._run_handle = handle
            started.set()
            try:
                await asyncio.wait_for(stopped.wait(), 5)
            finally:
                session._run_handle = original_handle
            assert stops == [handle]
        elif user_message == "next request":
            next_started.set()
        elif user_message == "after stop":
            after_stop_started.set()
        return "fixture response"

    async def cleanup(directory):
        assert directory is scratch
        cleanups.append(tuple(turns))
        return []

    monkeypatch.setattr(Path, "resolve", resolve)
    monkeypatch.setattr(cli, "_run_session_turn", record_turn)
    monkeypatch.setattr(cli, "acleanup_skill_scratch_dir", cleanup)
    monkeypatch.setattr(cli_input, "TerminalInput", ScriptedTerminal)
    with create_pipe_input() as pipe:
        status = cli.main()
    captured = capsys.readouterr()

    assert status == 0, captured
    errors = [line for line in captured.out.splitlines() if line.startswith("Error: ")]
    assert len(errors) == 2, captured.out
    assert error_text in errors[0]
    assert "teardown.txt" in errors[1]
    assert "No active run" not in captured.out
    assert "Queued message" not in captured.out
    assert turns == ["first request", "next request", "after stop"]
    assert cleanups == [tuple(turns[:1]), tuple(turns[:2]), tuple(turns)]
    command, = controls
    assert command.payload["input"]["blocks"][1]["uri"] == guidance.as_uri()


def test_input_timeout_settles_the_active_run(steering_workspace, monkeypatch, capsys):
    _, scratch = steering_workspace
    started = asyncio.Event()
    stopped = asyncio.Event()
    calls = []
    inputs = iter(["first request", "timeout", "/exit"])

    class ScriptedTerminal(cli_input.TerminalInput):
        def __init__(self, **kwargs):
            super().__init__(**kwargs, output=DummyOutput(), input=pipe)

        async def read(self, **kwargs):
            text = next(inputs)
            if text == "timeout":
                await asyncio.wait_for(started.wait(), 5)
                raise TimeoutError("fixture input timeout")
            return text

    async def record_turn(session, **kwargs):
        original_handle = session.run_handle

        async def cancel():
            calls.append("cancel")
            stopped.set()

        session._run_handle = SimpleNamespace(is_active=True, cancel=cancel)
        started.set()
        try:
            await asyncio.wait_for(stopped.wait(), 5)
        finally:
            session._run_handle = original_handle
            calls.append("settled")

    async def cleanup(directory):
        assert directory is scratch
        calls.append("cleanup")
        return []

    monkeypatch.setattr(cli_input, "TerminalInput", ScriptedTerminal)
    monkeypatch.setattr(cli, "_run_session_turn", record_turn)
    monkeypatch.setattr(cli, "acleanup_skill_scratch_dir", cleanup)
    with create_pipe_input() as pipe:
        assert cli.main() == 0

    captured = capsys.readouterr()
    assert captured.out.count("Error: fixture input timeout") == 1
    assert not captured.err
    assert calls == ["cancel", "settled", "cleanup"]
