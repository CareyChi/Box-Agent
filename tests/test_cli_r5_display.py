"""R5: exercise live CLI paths without a provider, real terminal or user profile."""

from collections import deque
from contextlib import nullcontext
import logging
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import yaml

from box_agent import cli, cli_rules_panel
from box_agent.cli_renderer import TerminalRenderer
from box_agent.cli_settings import cyclable_permission_modes
from box_agent.events import SubAgentEvent, SummarizationEvent, ToolCallResult, ToolCallStart
from box_agent.schema import Message, StreamEvent


@pytest.fixture
def startup(tmp_path, monkeypatch):
    from box_agent.tools import obsidian_tool

    home = tmp_path / "home"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    home.mkdir()
    monkeypatch.chdir(workspace)
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    monkeypatch.setattr(obsidian_tool, "obsidian_config_path", lambda: home / "config" / "obsidian.json")
    monkeypatch.setattr(cli, "_trust_dialog_available", lambda: False)
    config = home / "config.yaml"
    config.write_text(yaml.safe_dump({
        "provider": "openai", "api_key": "fixture-key", "model": "fixture-model",
        "api_base": "https://fixture.invalid/v1", "context_window": 32768, "max_output_tokens": 2048,
        "agent": {"enable_memory": False, "enable_memory_extraction": False},
        "tools": {"enable_mcp": False, "enable_skills": False, "enable_sub_agent": False,
                  "enable_bash": False, "enable_file_tools": False},
    }), encoding="utf-8")
    return dict(workspace_dir=workspace, config_file=config, verify_api=False, sandbox_mode=False,
                session_id="display-test")


@pytest.mark.parametrize(("task", "stream_input", "panels"), [
    ("prompt", False, False), (None, True, False), (None, False, False), (None, False, True),
])
async def test_retry_prints_until_a_real_indicator_is_attached(
    startup, monkeypatch, capsys, task, stream_input, panels,
):
    class RetryProbe:
        @property
        def retry_scheduled_callback(self):
            raise AssertionError

        @retry_scheduled_callback.setter
        def retry_scheduled_callback(self, callback):
            self.retry_callback(RuntimeError("busy\x1b[2J"), 1)
            raise RuntimeError("stop before connection")

    monkeypatch.setattr(cli.cli_panels, "interactive_panels", lambda *a, **kw: panels)
    monkeypatch.setattr(cli, "build_llm_client", lambda **kw: RetryProbe())
    with pytest.raises(RuntimeError, match="stop before connection"):
        await cli.run_agent(**startup, task=task, stream_input=stream_input, cli_options={"agent": "original"})
    captured = capsys.readouterr()
    target, other = ((captured.err, captured.out) if task or stream_input else (captured.out, captured.err))
    assert "LLM call failed (attempt 1): busy" in target and "\x1b[2J" not in target
    assert "Retrying in " in target and "(attempt 2)" in target
    assert "Retrying in " not in other and "LLM call failed" not in other


async def test_retry_with_live_indicator_does_not_duplicate_warning(startup, monkeypatch, capsys):
    async def inspect(session, *, retry_indicator, **kwargs):
        retry_indicator.invalidate = lambda: None
        client = session._terminal_base_client
        error = RuntimeError("retry reason")
        client.retry_callback(error, 1)
        client.retry_scheduled_callback(error, 1, 3, 10)
        fragments = retry_indicator.fragments(80)
        retry_indicator.clear()
        assert "retry reason · retrying in " in "".join(text for _, text in fragments)
        return 0

    monkeypatch.setattr(cli.cli_panels, "interactive_panels", lambda *a, **kw: True)
    monkeypatch.setattr(cli, "_run_interactive_terminal", inspect)
    assert await cli.run_agent(**startup, cli_options={"agent": "original"}) == 0
    captured = capsys.readouterr()
    assert "retry reason" not in captured.out + captured.err


async def test_yaml_mode_is_a_default_not_a_resume_or_cli_override(startup, monkeypatch):
    from box_agent.cli_settings import save_settings

    path = startup["config_file"]
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    path = path.parent / "config" / "config.yaml"
    path.parent.mkdir()
    startup["config_file"] = path
    seen = []

    async def inspect(session, **kwargs):
        seen.append((session.permission_mode, session.config.tools.allow_full_access,
                     "full" in cyclable_permission_modes(session)))
        return 0

    monkeypatch.setattr(cli, "_run_interactive_terminal", inspect)
    for index, (mode, options) in enumerate([
        ("plan", {"agent": "original"}), ("full", {}), ("full", {"permission_mode": "acceptEdits"}),
        ("full", {"agent": "original"}), ("full", {"agent": "original"}),
    ]):
        if index >= 3:
            startup["session_id"] = f"fresh-{index}"
        if index == 4:
            save_settings({"permission_mode": "default"}, workspace=startup["workspace_dir"])
        config["tools"]["permission_mode"] = mode
        path.write_text(yaml.safe_dump(config), encoding="utf-8")
        assert await cli.run_agent(**startup, cli_options=options) == 0
    assert seen == [("plan", False, False), ("plan", False, False), ("acceptEdits", False, False),
                    ("full", True, True), ("default", False, False)]


async def test_resume_full_mode_is_cyclable_unless_explicitly_overridden(startup, monkeypatch):
    seen = []

    async def inspect(session, **kwargs):
        seen.append((kwargs["settings"].permission_mode, "full" in cyclable_permission_modes(session)))
        return 0

    monkeypatch.setattr(cli, "_run_interactive_terminal", inspect)
    for options in ({"agent": "original", "permission_mode": "full"}, {}, {"permission_mode": "default"}):
        assert await cli.run_agent(**startup, cli_options=options) == 0
    assert seen == [("full", True), ("full", True), ("default", False)]


async def test_interactive_invalid_summary_routes_warning_to_log_and_reports_fallback(
    startup, monkeypatch, capsys, caplog,
):
    from box_agent.kernel.context_engine import _maybe_summarize

    class InvalidSummary:
        async def generate_stream(self, **kwargs):
            yield StreamEvent(type="text", delta="invalid")
            yield StreamEvent(type="finish", finish_reason="stop")

    async def inspect(session, **kwargs):
        history = [Message(role="system", content="prefix"), Message(role="user", content="go on")]
        result = await _maybe_summarize(InvalidSummary(), history, token_limit=10000, api_total_tokens=0,
                                        skip_check=False, force=True)
        assert result.mode == "fallback"
        TerminalRenderer(theme="plain").render(SummarizationEvent(
            estimated_tokens=3000, api_tokens=0, token_limit=10000, estimated_after=result.estimated_after,
            mode=result.mode, error=result.error,
        ))
        logging.getLogger("box_agent.core").warning("other warning")
        return 0

    monkeypatch.setattr(cli, "_run_interactive_terminal", inspect)
    assert await cli.run_agent(**startup, cli_options={"agent": "original"}) == 0
    captured = capsys.readouterr()
    visible = captured.out + captured.err + caplog.text
    assert "  ⎿  No new summary · 3,000 →" in captured.out and "local fallback" in captured.out
    assert "Compacted" not in captured.out and "ctrl+o" not in captured.out
    assert "other warning" in visible and "summarization failed" not in visible and "<summary>" not in visible
    log = startup["config_file"].parent / "log" / f"compaction_{os.getpid()}.log"
    saved = log.read_text(encoding="utf-8")
    assert "summarization failed" in saved and "using local fallback" in saved


async def test_denials_recorded_in_live_turn_without_rendering_including_hidden_child_calls(monkeypatch):
    pending = deque()
    monkeypatch.setattr(cli_rules_panel, "_RECENT_DENIALS", pending)

    def context_options(session, options, *, relative_user_boundary):
        assert relative_user_boundary is True
        return options

    monkeypatch.setattr("box_agent.context_control.context_run_options", context_options)
    denied = ToolCallResult("same", "bash", False, "", user_visible=False, policy_decision={"decision": "deny"})
    events = [
        ToolCallStart("same", "bash", {"command": "parent"}, user_visible=False),
        SubAgentEvent("call", "child", ToolCallStart("same", "bash", {"command": "child"}), "child-id"),
        denied, SubAgentEvent("call", "child", denied, "child-id"),
    ]

    async def stream():
        for event in events:
            yield SimpleNamespace(payload=event)

    async def no_render(agent, payloads):
        assert [payload async for payload in payloads] == events

    handle = nullcontext()
    handle.events = stream
    handle.result = AsyncMock(return_value=SimpleNamespace(final_content="ok"))
    monkeypatch.setattr(cli.AgentService, "start", AsyncMock(return_value=handle))
    monkeypatch.setattr(cli, "render_agent_events", no_render)
    session = SimpleNamespace(
        _terminal_settings={}, require_plan_approval=False, build_run_options=lambda **kw: object(),
        agent=SimpleNamespace(_cli_renderer=TerminalRenderer(theme="plain")),
    )
    await cli._run_session_turn(session, user_message="test", session_id="live")
    assert list(pending) == ["Bash(child)", "Bash(parent)"]
