from __future__ import annotations

import subprocess
import sys

import pytest

from box_agent import cli
from box_agent.cli_commands import SessionSwitch
from tests.test_cli_headless_session_args import cli as session_cli


def test_session_switch_disables_replay(start_terminal, monkeypatch):
    from tests.test_cli_startup_attach import start_terminal as unused
    workspace, run = start_terminal
    calls = []

    async def fake_agent(*args, **kwargs):
        calls.append(kwargs["replay_history"])
        if len(calls) == 1:
            raise SessionSwitch("same-session")
        return 0

    monkeypatch.setattr(cli, "run_agent", fake_agent)
    run([], [])
    assert calls == [True, False]


@pytest.fixture
def start_terminal(request):
    from tests.test_cli_startup_attach import start_terminal as fixture
    return request.getfixturevalue("terminal_fixture")


from tests.test_cli_startup_attach import start_terminal as terminal_fixture


@pytest.mark.parametrize("bad_config", ["invalid", "unconfigured"])
def test_fork_after_config_validation(session_cli, bad_config):
    run, _, _, home = session_cli
    original = run("-p", "history", "--session-id", "parent")
    assert original.returncode == 0, original.stderr
    from box_agent.session_control import SessionService
    service = SessionService(home / "sessions")
    before = {p.name for p in (home / "sessions").iterdir()}
    config = home / "config.yaml"
    config.write_text("[broken" if bad_config == "invalid" else "provider: openai\napi_key: YOUR_API_KEY_HERE\nmodel: fixture\n", encoding="utf-8")
    result = run("-p", "next", "--resume", "parent", "--fork-session")
    assert result.returncode == 1
    assert {p.name for p in (home / "sessions").iterdir()} == before


def test_doctor_timeout_is_unknown(monkeypatch):
    monkeypatch.setattr(cli, "_cli_node_execution_env", lambda: ("npx", {"PLAYWRIGHT_BROWSERS_PATH": "fixture"}))
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("npx", 10)
    monkeypatch.setattr(subprocess, "run", timeout)
    assert "unknown (timed out)" in str(cli._doctor_browser_status())


def test_doctor_browser_output_uses_utf8_with_replacement(monkeypatch):
    execution_env = {"PLAYWRIGHT_BROWSERS_PATH": "fixture"}
    monkeypatch.setattr(cli, "_cli_node_execution_env", lambda: ("npx", execution_env))
    calls = []

    def fake_run(*args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(
            args[0],
            0,
            stdout="Download url: https://example.com/chromium.zip\n",
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)

    status = cli._doctor_browser_status()

    assert calls == [
        (
            (["npx", "-y", "playwright", "install", "--dry-run", "chromium"],),
            {
                "capture_output": True,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "timeout": 10,
                "env": execution_env,
            },
        )
    ]
    assert status == {
        "status": "warning",
        "message": "Chromium not installed in fixture (run `box-agent install-browser`)",
        "npx": "npx",
        "browsers_path": "fixture",
        "returncode": 0,
    }
