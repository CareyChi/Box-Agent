from __future__ import annotations

import json
import re
import shlex
import sys
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
import yaml
from prompt_toolkit import patch_stdout

from box_agent import cli, cli_input


@pytest.fixture
def start_terminal(tmp_path, monkeypatch, capsys):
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

    # 夹具启动的是现代输入的交互 CLI：预置信任记录，避开首次信任对话（ui.md §5.7）
    from box_agent.cli_trust import record_trust
    record_trust(home, workspace)

    async def base_tools(*args, **kwargs):
        return [], None, None, None

    monkeypatch.setattr(cli, "initialize_base_tools", base_tools)
    monkeypatch.setattr(cli, "add_workspace_tools", lambda *args, **kwargs: None)

    def run(attachments, commands):
        inputs = iter([*commands, "/exit"])
        messages = []

        class Terminal:
            def __init__(self, **kwargs):
                self.session = SimpleNamespace(completer=SimpleNamespace())

            def configure_host(self, **kwargs):
                pass

            def set_editor_mode(self, mode):
                self.editor_mode = mode

            def write_sequence(self, text):
                pass

            async def read(self, **kwargs):
                return next(inputs)

            def set_busy(self, busy):
                pass

            def restore_draft(self, draft):
                self.draft = draft

            def take_draft(self):
                draft, self.draft = getattr(self, "draft", ""), ""
                return draft

            async def finish_read(self, task):
                return await task if task is not None else None

        async def record_turn(session, *, user_message, **kwargs):
            messages.append(user_message)
            return "fixture response"

        monkeypatch.setattr(cli_input, "TerminalInput", Terminal)
        monkeypatch.setattr(cli, "_run_session_turn", record_turn)
        argv = ["box-agent", "--config", str(config), "--workspace", str(workspace),
                "--no-verify-api", "--no-sandbox"]
        for path in attachments:
            argv.extend(["--attach", path])
        monkeypatch.setattr(sys, "argv", argv)
        status = cli.main()
        captured = capsys.readouterr()
        assert status == 0, captured
        pending = [json.loads(match)["attachments"] for match in
                   re.findall(r'^\{\n  "attachments": \[[^\]]*\]\n\}', captured.out, re.MULTILINE)]
        return messages, pending, captured.out

    return workspace, run


def test_startup_attachments_are_listed_and_sent_once(start_terminal):
    workspace, run = start_terminal
    files = [workspace / "notes with spaces.txt", workspace / "owner's notes.txt"]
    for path in files:
        path.write_text("fixture attachment", encoding="utf-8")
    names = [path.name for path in files]

    messages, pending, _ = run([*names, names[0]], ["/files", "first request", "/files", "second request"])

    assert pending[-2:] == [names, []]
    first, second = messages
    assert first.blocks[0] == {"type": "text", "text": "first request"}
    assert [block["uri"] for block in first.blocks[1:]] == [path.as_uri() for path in files]
    assert second == "second request"


@pytest.mark.parametrize("filename, error", [
    ("../outside.txt", "File references must be inside the current workspace"),
    ("missing.txt", "missing.txt"),
])
def test_invalid_startup_attachment_reports_the_slash_command_error(start_terminal, filename, error):
    workspace, run = start_terminal
    (workspace.parent / "outside.txt").write_text("outside", encoding="utf-8")
    (workspace / "valid.txt").write_text("inside", encoding="utf-8")

    _, pending, output = run([filename, "valid.txt"], [f"/attach {shlex.quote(filename)}", "/files"])

    errors = [line for line in output.splitlines() if line.startswith("Error: ")]
    assert len(errors) == 2
    assert errors[0] == errors[1]
    assert error in errors[0]
    assert pending[-1] == ["valid.txt"]
