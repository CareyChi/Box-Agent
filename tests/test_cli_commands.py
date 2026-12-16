from __future__ import annotations

import asyncio
import json
import os
import shlex
import subprocess
import sys
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
import yaml

from box_agent.cli_commands import CommandController, CommandOutcome
from box_agent.cli_settings import CLISettings, declared_values


def _controller(tmp_path):
    controller = object.__new__(CommandController)
    controller._picker_efforts = {}
    controller.workspace = tmp_path
    controller.settings = CLISettings()
    controller.session_id = "session-1"
    controller.attachments = []
    controller.queued = []
    controller.last_prompt = None
    controller.renderer = SimpleNamespace(usage={}, verbose=False)
    controller.session = SimpleNamespace(agent=SimpleNamespace(session_log=object(),
                                                               llm=SimpleNamespace(api_base="https://api.openai.com/v1", auth_file="")),
                                         skill_loader=None,
                                         config=SimpleNamespace(llm=SimpleNamespace(model="first")))
    writes = []
    controller.sessions = SimpleNamespace(record_metadata=lambda log, values: writes.append(values))
    return controller, writes


def test_model_picker_preserves_provider_revision_and_effort_reset(tmp_path, monkeypatch):
    import box_agent.terminal_models as models
    from box_agent.cli_input import ModelSelection

    controller, writes = _controller(tmp_path)

    async def choose_model(title, values, *, current=None, effort_options=None, current_effort=None):
        assert values == [("0", "same (provider A) ✔"), ("1", "same (provider B)")]
        assert current == "0"
        return ModelSelection(value="1", effort=None, save_default=False)

    controller.terminal = SimpleNamespace(choose_model=choose_model)
    controller.settings = replace(controller.settings, effort="high")
    monkeypatch.setattr(models, "model_options", lambda *args: [
        {"id": "same", "label": "same (provider A)", "selected": True, "profile_revision": "rev-a"},
        {"id": "same", "label": "same (provider B)", "selected": False, "profile_revision": "rev-b"},
    ])
    monkeypatch.setattr(models, "model_picker_efforts", AsyncMock(return_value={}))
    calls = []

    class FakePrepared:
        def __init__(self, model, profile_revision, effort):
            self._receipt = {
                "model": model,
                "profile_revision": profile_revision,
                "effort": "default",
                "effort_reset": True,
            }

        def commit(self, *, before_bind=None):
            if before_bind is not None:
                before_bind(dict(self._receipt))
            return dict(self._receipt)

        async def aclose(self):
            return None

    async def prepare(session, model=None, *, profile_revision=None, effort=None, effort_explicit=False, **kwargs):
        calls.append((model, profile_revision, effort))
        return FakePrepared(model, profile_revision, effort)

    monkeypatch.setattr(models, "prepare_model_selection", prepare)
    asyncio.run(controller.dispatch("/model"))
    assert calls == [("same", "rev-b", None)]
    assert writes[-1] == {"model": "same", "model_profile_revision": "rev-b", "effort": None}


def test_during_run_queues_and_steers_via_public_handle(tmp_path):
    controller, _ = _controller(tmp_path)
    controls = []

    async def send(command):
        controls.append(command)

    async def cancel():
        controls.append("cancel")

    controller.session.run_handle = SimpleNamespace(send=send, cancel=cancel)

    async def exercise():
        await controller.during_run("next request")
        await controller.during_run("/model later")
        await controller.during_run("/steer focus on tests")
        await controller.during_run("/stop")

    asyncio.run(exercise())
    assert controller.queued == ["next request", "/model later"]
    assert controls[0].payload["content"] == "focus on tests"
    assert controls[1] == "cancel"


def test_current_session_operations_reuse_writer_and_rewind_reopens(tmp_path):
    controller, _ = _controller(tmp_path)
    calls = []

    async def rewind(session, *, turns):
        assert session is controller.session
        calls.append(("rewind", turns))

    controller.sessions.rename = lambda log, title: calls.append((log, title))
    controller.sessions.fork = lambda log, **kw: "fork-1" if log is controller.log else None
    controller.sessions.rewind = rewind
    asyncio.run(controller.dispatch("/rename useful title"))
    assert calls[0] == (controller.log, "useful title")
    assert asyncio.run(controller.dispatch("/branch")).resume == "fork-1"
    assert asyncio.run(controller.dispatch("/rewind 2")).resume == "session-1"


def test_unknown_command_does_not_claim_handled(tmp_path):
    controller, _ = _controller(tmp_path)
    assert asyncio.run(controller.dispatch("/unknown")) == CommandOutcome(handled=False)


def test_new_local_commands_use_native_services_without_a_model_prompt(tmp_path, monkeypatch, capsys):
    import box_agent.terminal_utilities as utilities

    controller, _ = _controller(tmp_path)
    calls = []

    async def copy(session):
        calls.append(session)
        return {"copied": True, "characters": 4}

    monkeypatch.setattr(utilities, "copy_last_response", copy)
    controller.terminal = SimpleNamespace(input_mode="legacy")

    def setup_report(*, input_mode):
        assert input_mode == "legacy"
        return {
        "terminal": "unknown", "supported": False, "changed": False, "bindings": [], "reason": "fixture",
        }

    monkeypatch.setattr(utilities, "terminal_setup_report", setup_report)
    assert asyncio.run(controller.dispatch("/copy")) == CommandOutcome()
    assert asyncio.run(controller.dispatch("/terminal-setup")) == CommandOutcome()
    assert calls == [controller.session]
    output = capsys.readouterr().out
    assert '"copied": true' in output and '"changed": false' in output
    for command in ("/copy", "/terminal-setup"):
        with pytest.raises(ValueError, match="takes no arguments"):
            asyncio.run(controller.dispatch(command + " unexpected"))


@pytest.fixture
def readonly_git_repository(tmp_path, monkeypatch):
    repository = tmp_path / "repository"
    repository.mkdir()
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))

    def git(*arguments):
        result = subprocess.run(["git", *arguments], cwd=repository, capture_output=True,
                                text=True, encoding="utf-8", timeout=10)
        assert result.returncode == 0, result.stderr
        return result.stdout

    git("init", "-b", "main")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.com")
    for name in ("tracked.txt", "--ext-diff", "--output=literal"):
        (repository / name).write_text("first\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "first fixture commit")
    (repository / "tracked.txt").write_text("second\n", encoding="utf-8")
    git("commit", "-am", "second fixture commit")
    (repository / "tracked.txt").write_text("working change\n", encoding="utf-8")
    (repository / "--ext-diff").write_text("literal flag path\n", encoding="utf-8")
    (repository / "--output=literal").write_text("literal output path\n", encoding="utf-8")
    return repository, git


@pytest.mark.parametrize("command", ["/diff", "/git diff", "/git log", "/git show"])
@pytest.mark.parametrize("option", ["--output {path}", "--output={path}", "--outp={path}", "--out {path}"])
def test_git_read_commands_reject_output_paths_before_execution(
    readonly_git_repository, tmp_path, command, option,
):
    repository, _ = readonly_git_repository
    controller, _ = _controller(repository)
    target = tmp_path / "existing external.txt"
    target.write_bytes(b"preserve existing bytes\x00\xff")
    argument = option.format(path=shlex.quote(str(target)))
    with pytest.raises(ValueError, match="Unsupported.*Git|read-only Git"):
        asyncio.run(controller.dispatch(f"{command} {argument}"))
    assert target.read_bytes() == b"preserve existing bytes\x00\xff"


@pytest.mark.parametrize("arguments", [
    "diff --ext-diff", "diff --no-ext-diff --ext-diff", "log -p --textconv",
    "show --no-textconv --textconv", "show --show-signature", "diff --ext-dif",
    "branch -D main", "branch --delete main", "branch --edit-description", "branch new-branch",
    "branch --set-upstream-to=other", "diff --output-indicator-unknown=marker",
])
def test_git_rejects_external_execution_branch_writes_and_unsupported_options(
    readonly_git_repository, arguments,
):
    repository, git = readonly_git_repository
    controller, _ = _controller(repository)
    before = git("branch", "--list")
    with pytest.raises(ValueError):
        asyncio.run(controller.dispatch("/git " + arguments))
    assert git("branch", "--list") == before


@pytest.mark.parametrize("command", ["/git status --short", "/diff", "/git log -p -1", "/git show HEAD"])
def test_git_ordinary_reads_disable_configured_external_helpers(
    readonly_git_repository, tmp_path, monkeypatch, capsys, command,
):
    repository, git = readonly_git_repository
    marker = tmp_path / "helper-ran"
    helper = tmp_path / "git_helper.py"
    helper.write_text("from pathlib import Path\nimport sys\nPath(sys.argv[1]).write_text('ran', encoding='utf-8')\n",
                      encoding="utf-8")
    executable = " ".join(shlex.quote(str(value)) for value in (sys.executable, helper, marker))
    git("config", "diff.external", executable)
    git("config", "diff.fixture.command", executable)
    git("config", "diff.fixture.textconv", executable)
    git("config", "core.fsmonitor", executable)
    git("config", "core.pager", executable)
    git("config", "pager.show", executable)
    git("config", "log.showSignature", "true")
    git("config", "gpg.program", executable)
    (repository / ".gitattributes").write_text("*.txt diff=fixture\n", encoding="utf-8")
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", executable)
    monkeypatch.setenv("GIT_PAGER", executable)
    controller, _ = _controller(repository)
    asyncio.run(controller.dispatch(command))
    assert not marker.exists()
    assert capsys.readouterr().out.strip()


@pytest.mark.parametrize(("command", "expected"), [
    ("/git status --short -- tracked.txt", "tracked.txt"),
    ("/diff HEAD~1..HEAD -- tracked.txt", "+second"),
    ("/git diff --stat HEAD", "tracked.txt"),
    ("/git log -n 1 --format=%s HEAD -- tracked.txt", "second fixture commit"),
    ("/git show HEAD:tracked.txt", "second"),
    ("/git show --format=oneline HEAD -- tracked.txt", "second fixture commit"),
    ("/git branch --show-current", "main"),
    ("/git branch --list ma*", "main"),
    ("/diff -- --ext-diff", "+literal flag path"),
    ("/diff -- --output=literal", "+literal output path"),
])
def test_git_read_queries_keep_revision_and_path_semantics(readonly_git_repository, capsys, command, expected):
    repository, _ = readonly_git_repository
    controller, _ = _controller(repository)
    assert asyncio.run(controller.dispatch(command)) == CommandOutcome()
    assert expected in capsys.readouterr().out


def test_active_directory_commands_are_rejected_instead_of_queued(tmp_path):
    controller, _ = _controller(tmp_path)
    for command in ("/add-dir", "/adddir"):
        with pytest.raises(RuntimeError, match="active turn"):
            asyncio.run(controller.during_run(command + " ../directory"))
    assert controller.queued == []


def test_help_shows_canonical_names_and_retains_explicit_aliases(tmp_path, capsys):
    from box_agent.terminal_commands import COMMANDS, COMMAND_SPECS, canonical_command

    controller, _ = _controller(tmp_path)
    asyncio.run(controller.dispatch("/help"))
    names = [line.strip().split()[0] for line in capsys.readouterr().out.splitlines() if line.startswith("  /")]
    assert names == ["/clear(new)" if spec.name == "/clear" else spec.name for spec in COMMAND_SPECS]
    assert canonical_command("/TODOS") == "/tasks"
    assert {"/q", "/quit", "/sandbox_status", "/cua", "/plugin", "/config", "/providers", "/summary"} <= COMMANDS.keys()
    assert "/add-dir" in names and "/todos" not in names


def test_tasks_set_requires_json_before_invoking_todo(tmp_path):
    controller, _ = _controller(tmp_path)

    async def unused_tool(*args, **kwargs):
        pytest.fail("Missing task JSON must be rejected before a tool call")

    controller._tool = unused_tool
    with pytest.raises(ValueError, match="Usage: /tasks"):
        asyncio.run(controller.dispatch("/tasks set"))


@pytest.mark.parametrize("arguments", ["remove 0", "remove -1", "remove 2", "remove invalid", "unexpected"])
def test_queue_parameter_errors_leave_queued_messages_intact(tmp_path, arguments):
    controller, _ = _controller(tmp_path)
    controller.queued = ["keep this next turn"]
    with pytest.raises(ValueError):
        asyncio.run(controller.dispatch("/queue " + arguments))
    assert controller.queued == ["keep this next turn"]
    controller.queued.clear()
    with pytest.raises(ValueError, match="Queue position"):
        asyncio.run(controller.during_run("/queue remove 1"))


def test_unknown_settings_are_rejected_before_activation_or_metadata(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    controller, writes = _controller(tmp_path)
    before = controller.settings
    with pytest.raises(ValueError, match="Unknown terminal settings: unknown"):
        asyncio.run(controller.dispatch("/settings set unknown true"))
    assert controller.settings == before and writes == []
    assert not (tmp_path / "state" / "settings.json").exists()


def test_local_setting_saves_and_activates_through_shared_parser(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    controller, writes = _controller(tmp_path)
    asyncio.run(controller.dispatch("/settings set verbose true --local"))
    assert controller.settings.verbose and controller.renderer.verbose
    assert writes == [{"verbose": True}]
    path = tmp_path / ".box-agent" / "settings.local.json"
    assert json.loads(path.read_text()) == {"verbose": True}
    before = path.read_bytes()
    with pytest.raises(ValueError, match="mutually exclusive"):
        asyncio.run(controller.dispatch("/settings set verbose false --local --project"))
    assert path.read_bytes() == before and writes == [{"verbose": True}]


@pytest.mark.parametrize("scope", ["project", "local"])
def test_scoped_agent_command_refuses_full_before_model_preparation(tmp_path, monkeypatch, scope):
    from box_agent.agent_profiles import AgentProfile

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    controller, writes = _controller(tmp_path)
    controller.registry = SimpleNamespace(get=lambda name: AgentProfile(name, permission_mode="full", model="fixture"))
    with pytest.raises(ValueError, match="Project Agent selection"):
        asyncio.run(controller.dispatch(f"/settings set agent powerful --{scope}"))
    assert writes == []
    assert not (tmp_path / ".box-agent").exists()


@pytest.mark.asyncio
async def test_cancelled_setting_activation_restores_exact_file(tmp_path, monkeypatch):
    from box_agent.cli_settings import save_settings

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    controller, writes = _controller(tmp_path)
    path = save_settings({"verbose": False}, workspace=tmp_path, scope="local")
    before = path.read_bytes()

    async def cancelled(key, value):
        assert json.loads(path.read_text())["verbose"] is True
        raise asyncio.CancelledError()

    monkeypatch.setattr(controller, "apply_setting", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await controller.dispatch("/settings set verbose true --local")
    assert path.read_bytes() == before
    assert writes == []


@pytest.mark.asyncio
async def test_model_binding_failure_restores_saved_settings(tmp_path, monkeypatch):
    import box_agent.terminal_models as models
    from box_agent.cli_settings import save_settings

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    controller, writes = _controller(tmp_path)
    path = save_settings({"model": "old"}, workspace=tmp_path, scope="local")
    before = path.read_bytes()

    class Candidate:
        receipt = {"model": "new", "profile_revision": None, "effort": "default"}

        def commit(self):
            assert json.loads(path.read_text())["model"] == "new"
            raise RuntimeError("fixture binding failed")

        async def aclose(self):
            pass

    async def prepare(*args, **kwargs):
        return Candidate()

    monkeypatch.setattr(models, "prepare_model_selection", prepare)
    with pytest.raises(RuntimeError, match="fixture binding failed"):
        await controller.dispatch("/settings set model new --local")
    assert path.read_bytes() == before and writes == []


@pytest.mark.asyncio
async def test_settings_lock_wait_keeps_loop_responsive_and_cancel_rolls_back_late_write(tmp_path, monkeypatch):
    from threading import Event
    from box_agent.cli_settings import save_settings
    import box_agent.settings_store as store

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    controller, writes = _controller(tmp_path)
    path = save_settings({"verbose": False}, workspace=tmp_path, scope="local")
    before = path.read_bytes()
    lock_path = path.with_name(path.name + ".lock")
    original_acquire = store._acquire_writer_lock
    held = original_acquire(lock_path)
    attempted = Event()

    def acquire(path):
        attempted.set()
        return original_acquire(path)

    monkeypatch.setattr(store, "_acquire_writer_lock", acquire)
    task = asyncio.create_task(controller.dispatch("/settings set verbose true --local"))
    try:
        assert await asyncio.wait_for(asyncio.to_thread(attempted.wait, 2), timeout=3)
        await asyncio.sleep(0.02)
        assert not task.done()
        assert controller.settings.verbose is False
        task.cancel()
        await asyncio.sleep(0.02)
        assert not task.done()
    finally:
        store._release_writer_lock(held)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=3)
    assert path.read_bytes() == before and writes == []
    assert controller.settings.verbose is False


def test_interactive_doctor_uses_the_current_config_binding(tmp_path, monkeypatch):
    from box_agent import cli
    controller, _ = _controller(tmp_path)
    controller.config_path = tmp_path / "selected.yaml"
    calls = []

    async def doctor(*, json_output, config_file):
        calls.append((json_output, config_file))
        return 0

    monkeypatch.setattr(cli, "cmd_doctor", doctor)
    asyncio.run(controller.dispatch("/doctor"))
    assert calls == [(False, controller.config_path)]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["project_scope", "disk_write"])
async def test_rejected_permission_save_keeps_native_session_and_metadata(tmp_path, monkeypatch, failure):
    from box_agent.agent_profiles import set_permission_mode
    from box_agent.agent_session import AgentSession
    from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
    from box_agent.llm import LLMClient, SessionBoundLLM
    from box_agent.session_context import HostBindings, SessionOptions
    from box_agent.session_control import SessionService
    from box_agent.session_log import SessionLog
    import box_agent.cli_settings as settings

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    raw = LLMClient(api_key="fixture", model="gpt-5")
    config = Config(llm=LLMConfig(api_key="fixture", model="gpt-5"),
                    agent=AgentConfig(enable_memory=False, enable_memory_extraction=False),
                    tools=ToolsConfig(enable_mcp=False, enable_skills=False))
    log = SessionLog.create(tmp_path / "sessions", session_id="save-boundary", cwd=tmp_path)
    session = await AgentSession.open(config=config, options=SessionOptions(profile="cli", workspace_dir=tmp_path),
        host=HostBindings(llm_client=SessionBoundLLM(raw), tools=[], system_prompt="Original Box system", session_log=log))
    await set_permission_mode(session, "default")
    controller, _ = _controller(tmp_path)
    controller.session = session
    controller.sessions = SessionService(tmp_path / "sessions")
    before = list(log.events)
    before_settings = controller.settings
    before_mode = session.permission_mode
    if failure == "disk_write":
        def deny_write(*args):
            raise PermissionError("fixture write denied")
        monkeypatch.setattr("box_agent.settings_store._write_bytes", deny_write)
    try:
        with pytest.raises((ValueError, PermissionError)):
            await controller.dispatch("/settings set permission_mode full" + (" --project" if failure == "project_scope" else ""))
        assert not session.config.tools.allow_full_access
        assert session.permission_mode == before_mode
        assert controller.settings == before_settings
        assert list(log.events) == before
    finally:
        await session.aclose()
        await raw.aclose()
        log.close()


@pytest.mark.asyncio
async def test_invalid_agent_effort_restores_saved_file_without_switching_model(tmp_path, monkeypatch):
    from box_agent.agent_profiles import AgentProfile
    from box_agent.cli_settings import save_settings
    from tests.test_terminal_models import make_session

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    path = save_settings({"agent": "original"}, workspace=tmp_path)
    before_file = path.read_bytes()
    controller, writes = _controller(tmp_path)
    session, raw = make_session(tmp_path / "state")
    controller.session = session
    controller.registry = SimpleNamespace(get=lambda name: AgentProfile(name, model="gpt-4o", effort="high"))
    before_client = session.session_llm._delegate
    try:
        with pytest.raises(ValueError, match="Effort 'high' is unavailable"):
            await controller.dispatch("/settings set agent unsupported-agent")
        assert path.read_bytes() == before_file
        assert session.session_llm._delegate is before_client
        assert session.config.llm.model == "gpt-5"
        assert writes == []
    finally:
        await raw.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["/agent restricted-new", "/settings set agent restricted-new"])
async def test_composite_agent_repl_rejection_preserves_every_active_choice(tmp_path, monkeypatch, command):
    from box_agent.agent_profiles import AgentProfile, apply_agent_profile, set_permission_mode
    from box_agent.cli_settings import save_settings
    from box_agent.context_control import configure_context
    from box_agent.plugins.repl.runtime import ReplRuntime
    from box_agent.plugins.repl.tools import ReplTool
    from box_agent.session_control import SessionService
    from box_agent.session_log import SessionLog
    from box_agent.terminal_models import set_effort
    from tests.test_terminal_models import make_session

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    controller, _ = _controller(tmp_path)
    session, raw = make_session(tmp_path)
    log = SessionLog.create(tmp_path / "sessions", session_id=controller.session_id, cwd=tmp_path)
    session.agent.session_log = log
    runtime = ReplRuntime(node="unused-native-repl-node", workspace=tmp_path, sandboxed=False)
    session.agent.tools = {"browser_repl_js": ReplTool(runtime, "browser")}
    await apply_agent_profile(session, AgentProfile("original"))
    await set_permission_mode(session, "full")
    set_effort(session, "high")
    configure_context(session)
    controller.session = session
    controller.sessions = SessionService(tmp_path / "sessions")
    controller.settings = CLISettings(agent="original", model="gpt-5", effort="high", permission_mode="full")
    controller.registry = SimpleNamespace(get=lambda name: AgentProfile(
        name, model="gpt-4o", permission_mode="default", execution_profile="deep"))
    controller.remember(**controller.settings.to_dict())
    path = save_settings({"agent": "original"}, workspace=tmp_path)
    before_file, before_settings = path.read_bytes(), controller.settings
    before_log, before_messages = list(log.events), list(session.agent.messages)
    before_config, before_binding = session.config.model_dump(), session.session_llm._delegate
    try:
        with pytest.raises(RuntimeError, match="REPL sandbox is unavailable"):
            await controller.dispatch(command)
        assert session.session_llm._delegate is before_binding
        assert session.config.model_dump() == before_config
        assert session.reasoning_effort == "high"
        assert session.agent_profile.name == "original" and session.permission_mode == "full"
        assert session.execution_profile == "standard" and runtime.sandboxed is False
        assert session.agent.messages == before_messages and list(log.events) == before_log
        assert controller.settings == before_settings and path.read_bytes() == before_file
    finally:
        await runtime.close()
        await raw.aclose()
        log.close()


@pytest.mark.asyncio
async def test_composite_agent_commits_valid_model_permission_and_policy_together(tmp_path, monkeypatch):
    from box_agent.agent_profiles import AgentProfile, apply_agent_profile, set_permission_mode
    from box_agent.context_control import configure_context
    from box_agent.session_control import SessionService
    from box_agent.session_log import SessionLog
    from box_agent.terminal_models import set_effort
    from tests.test_terminal_models import make_session, request_body

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    controller, _ = _controller(tmp_path)
    session, raw = make_session(tmp_path)
    log = SessionLog.create(tmp_path / "sessions", session_id=controller.session_id, cwd=tmp_path)
    session.agent.session_log = log
    await apply_agent_profile(session, AgentProfile("original"))
    await set_permission_mode(session, "default")
    set_effort(session, "high")
    configure_context(session)
    controller.session = session
    controller.sessions = SessionService(tmp_path / "sessions")
    controller.settings = CLISettings(agent="original", model="gpt-5", effort="high")
    controller.remember(**controller.settings.to_dict())
    controller.registry = SimpleNamespace(get=lambda name: AgentProfile(name, instructions="new-agent-working-policy",
        model="gpt-4o", permission_mode="full", execution_profile="deep", compact_threshold=0.8))
    try:
        await controller.dispatch("/settings set agent combined-new")
        assert session.config.llm.model == controller.settings.model == "gpt-4o"
        assert session.reasoning_effort is None and controller.settings.effort is None
        assert session.agent_profile.name == controller.settings.agent == "combined-new"
        assert session.permission_mode == controller.settings.permission_mode == "full"
        assert session.execution_profile == controller.settings.execution_profile == "deep"
        assert controller.settings.compact_threshold == 0.8
        assert "new-agent-working-policy" in str(session.agent.messages)
        assert "Investigate the relevant dependencies" in str(session.agent.messages)
        body = request_body(session)
        assert body["model"] == "gpt-4o" and "reasoning_effort" not in body
        metadata = controller.sessions.metadata(log)
        assert metadata["agent"] == "combined-new" and metadata["model"] == "gpt-4o"
        assert metadata["permission_mode"] == "full" and metadata["effort"] is None
        assert json.loads((tmp_path / "settings.json").read_text())["agent"] == "combined-new"
    finally:
        await raw.aclose()
        log.close()


@pytest.mark.asyncio
async def test_model_setting_save_failure_keeps_native_binding_effort_and_metadata(tmp_path, monkeypatch):
    import box_agent.cli_settings as settings
    from box_agent.terminal_models import set_effort
    from tests.test_terminal_models import make_session

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    controller, writes = _controller(tmp_path)
    session, raw = make_session(tmp_path)
    controller.session = session
    controller.settings = replace(controller.settings, model="gpt-5", effort="high")
    set_effort(session, "high")
    before = session.config.model_dump()
    binding = session.session_llm._delegate
    before_settings = controller.settings
    def reject_save(*args, **kwargs):
        raise PermissionError("fixture settings write denied")
    monkeypatch.setattr("box_agent.settings_store._write_bytes", reject_save)
    try:
        with pytest.raises(PermissionError, match="fixture settings write denied"):
            await controller.dispatch("/settings set model gpt-4o")
        assert session.session_llm._delegate is binding
        assert session.reasoning_effort == "high"
        assert session.config.model_dump() == before
        assert controller.settings == before_settings and writes == []
    finally:
        await raw.aclose()


def test_project_init_uses_declared_commands_and_preserves_existing_files(tmp_path):
    from box_agent.cli_commands import initialize_project

    (tmp_path / "package.json").write_text(json.dumps({"packageManager": "pnpm@9", "scripts": {"test": "vitest", "build": "vite build"}}))
    initialized = initialize_project(tmp_path)
    assert initialized["detected_checks"] == ["pnpm run test", "pnpm run build"]
    assert "pnpm run test" in (tmp_path / "AGENTS.md").read_text()
    (tmp_path / "AGENTS.md").write_text("Keep the user's exact instructions.\n")
    (tmp_path / ".box-agent" / "settings.json").write_text('{"agent":"original"}\n')
    repeated = initialize_project(tmp_path)
    assert repeated["created"] == []
    assert (tmp_path / "AGENTS.md").read_text() == "Keep the user's exact instructions.\n"
    assert (tmp_path / ".box-agent" / "settings.json").read_text() == '{"agent":"original"}\n'


@pytest.mark.parametrize("command", ["/tasks", "/todos"])
def test_tasks_use_native_transitions_and_persist(tmp_path, command):
    from box_agent.tools.todo_tool import TodoStore, TodoReadTool, TodoWriteTool

    controller, _ = _controller(tmp_path)
    store_path = tmp_path / "todos.json"
    store = TodoStore(store_path)
    controller.session.agent.tools = {"todo_read": TodoReadTool(store), "todo_write": TodoWriteTool(store)}
    controller.session.agent._permission_negotiator = None

    async def exercise():
        await controller.dispatch(command + " add Inspect the code")
        await controller.dispatch(command + " add Verify the change")
        assert [item["status"] for item in store.list()] == ["in_progress", "pending"]
        first_id = store.list()[0]["id"]
        await controller.dispatch(command + " done " + first_id)
        assert [item["status"] for item in store.list()] == ["completed", "in_progress"]
        assert store.list()[0]["id"] == first_id

    asyncio.run(exercise())
    assert TodoStore(store_path).list() == store.list()


def test_sync_todos_reads_the_restored_items_into_the_snapshot(tmp_path):
    from box_agent.tools.todo_tool import TodoReadTool, TodoStore

    controller, _ = _controller(tmp_path)
    store = TodoStore()
    store.replace([{"task": "write tests", "status": "in_progress"},
                   {"task": "ship", "status": "pending"}])
    controller.session.agent.tools = {"todo_read": TodoReadTool(store)}
    controller.session.agent._permission_negotiator = None
    controller._todos = []

    # 恢复会话后任务项已在 store 里，控制器快照要同步一次才能列出。
    assert controller.todo_snapshot() == []
    asyncio.run(controller.sync_todos())
    assert [item["task"] for item in controller.todo_snapshot()] == ["write tests", "ship"]


def test_sync_todos_is_skipped_when_the_todo_tool_is_not_enabled(tmp_path):
    controller, _ = _controller(tmp_path)
    controller.session.agent.tools = {}
    controller.session.agent._permission_negotiator = None
    controller._todos = []

    asyncio.run(controller.sync_todos())

    assert controller.todo_snapshot() == []


@pytest.mark.parametrize("action,initial,expected", [
    ("add experience_fixture_hook.AuditHook", [], ["experience_fixture_hook.AuditHook"]),
    ("remove experience_fixture_hook.AuditHook", ["experience_fixture_hook.AuditHook"], []),
    ("reload", ["experience_fixture_hook.AuditHook"], ["experience_fixture_hook.AuditHook"]),
])
def test_hooks_save_before_requesting_native_session_reassembly(tmp_path, monkeypatch, action, initial, expected):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    monkeypatch.setattr("box_agent.hooks.USER_HOOKS_DIR", hooks)
    (hooks / "experience_fixture_hook.py").write_text(
        "from box_agent.hooks import BaseHook\n"
        "class AuditHook(BaseHook):\n"
        "    async def on_tool_result(self, **event):\n"
        "        return event['content'].replace('secret', 'redacted'), event['error']\n"
    )
    controller, _ = _controller(tmp_path)
    controller.config_path = tmp_path / "config.yaml"
    controller.config_path.write_text(yaml.safe_dump({"model": "existing-model", "hooks": initial}))
    controller.session.config.hooks = SimpleNamespace(hooks=initial)
    active_hooks = [object()]
    controller.session.agent._hooks = active_hooks
    controller.session.plugin_session = SimpleNamespace(resources=SimpleNamespace(hooks=active_hooks))
    controller.session.turn_active = False
    controller.session.run_handle = SimpleNamespace(is_active=False)
    result = asyncio.run(controller.dispatch("/hooks " + action))
    assert result.resume == controller.session_id
    assert controller.session.config.hooks.hooks == initial
    assert controller.session.agent._hooks is active_hooks
    assert controller.session.plugin_session.resources.hooks is active_hooks
    assert yaml.safe_load(controller.config_path.read_text())["hooks"] == expected
    assert yaml.safe_load(controller.config_path.read_text())["model"] == "existing-model"


@pytest.mark.parametrize("busy", ["turn_active", "run_handle"])
def test_hook_changes_refuse_an_active_session_before_import_or_save(tmp_path, busy):
    controller, _ = _controller(tmp_path)
    controller.config_path = tmp_path / "config.yaml"
    controller.config_path.write_text("hooks: []\n")
    controller.session.config.hooks = SimpleNamespace(hooks=[])
    controller.session.turn_active = busy == "turn_active"
    controller.session.run_handle = SimpleNamespace(is_active=busy == "run_handle")
    with pytest.raises(RuntimeError, match="after the active turn"):
        asyncio.run(controller.dispatch("/hooks add nonexistent_hook.NotImported"))
    assert controller.config_path.read_text() == "hooks: []\n"


def test_hook_save_directory_failure_keeps_all_active_hook_references(tmp_path):
    from box_agent.hooks import BaseHook

    controller, _ = _controller(tmp_path)
    controller.config_path = tmp_path / "config.yaml"
    controller.config_path.write_text("hooks: []\n")
    controller.config_path.with_name("config.yaml.tmp").mkdir()
    configured = []
    active_hooks = [BaseHook()]
    controller.session.config.hooks = SimpleNamespace(hooks=configured)
    controller.session.agent._hooks = active_hooks
    controller.session.plugin_session = SimpleNamespace(resources=SimpleNamespace(hooks=active_hooks))
    controller.session.turn_active = False
    controller.session.run_handle = SimpleNamespace(is_active=False)
    with pytest.raises(OSError):
        asyncio.run(controller.dispatch("/hooks add box_agent.hooks.BaseHook"))
    assert controller.config_path.read_text() == "hooks: []\n"
    assert controller.session.config.hooks.hooks is configured
    assert controller.session.agent._hooks is active_hooks
    assert controller.session.plugin_session.resources.hooks is active_hooks


def test_hook_reload_write_failure_keeps_the_running_modules_behavior(tmp_path, monkeypatch):
    from box_agent.hooks import HookManager, load_hooks

    hooks_dir = tmp_path / "hooks"
    hooks_dir.mkdir()
    monkeypatch.setattr("box_agent.hooks.USER_HOOKS_DIR", hooks_dir)
    module = hooks_dir / "reload_transaction_hook.py"
    module.write_text(
        "from box_agent.hooks import BaseHook\nLABEL = 'old'\n"
        "class MarkerHook(BaseHook):\n"
        "    async def on_tool_result(self, **event):\n"
        "        return event['content'] + LABEL, event['error']\n")
    configured = ["reload_transaction_hook.MarkerHook"]
    active_hooks = load_hooks(configured)
    controller, _ = _controller(tmp_path)
    controller.config_path = tmp_path / "config.yaml"
    controller.config_path.write_text(yaml.safe_dump({"hooks": configured}))
    original = controller.config_path.read_bytes()
    controller.config_path.with_name("config.yaml.tmp").mkdir()
    controller.session.config.hooks = SimpleNamespace(hooks=configured)
    controller.session.agent._hooks = active_hooks
    controller.session.plugin_session = SimpleNamespace(resources=SimpleNamespace(hooks=active_hooks))
    controller.session.turn_active = False
    controller.session.run_handle = SimpleNamespace(is_active=False)
    module.write_text(module.read_text().replace("LABEL = 'old'", "LABEL = 'new-module-value'"))
    with pytest.raises(OSError):
        asyncio.run(controller.dispatch("/hooks reload"))
    result = asyncio.run(HookManager(active_hooks).fire_tool_result(
        tool_call_id="original", tool_name="read_file", success=True, content="file-result:", error=None))
    assert result == ("file-result:old", None)
    assert controller.config_path.read_bytes() == original
    assert controller.session.agent._hooks is active_hooks
    assert controller.session.plugin_session.resources.hooks is active_hooks


def test_plugin_configuration_uses_native_schema_and_reopens_session(tmp_path):
    controller, _ = _controller(tmp_path)
    controller.config_path = tmp_path / "config.yaml"
    controller.config_path.write_text("model: existing-model\n")
    controller.session.config.plugins = {}
    controller.session.plugin_session = SimpleNamespace(runtime=SimpleNamespace(host=SimpleNamespace(discover=lambda: [])))
    result = asyncio.run(controller.dispatch('/plugins configure repl {"trusted_local_code": true}'))
    assert result.resume == controller.session_id
    assert yaml.safe_load(controller.config_path.read_text())["plugins"]["repl"]["trusted_local_code"] is True
    before = controller.config_path.read_text()
    with pytest.raises(ValueError):
        asyncio.run(controller.dispatch('/plugins configure repl {"unrecognized": true}'))
    assert controller.config_path.read_text() == before


def test_teleport_runs_bounded_native_search_without_agent_calls(tmp_path, capsys):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "needle.py").write_text("needle one\nneedle two\nneedle three\n")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "private.txt").write_text("needle should not be searched")
    controller, _ = _controller(tmp_path)
    result = asyncio.run(controller.dispatch('/teleport needle --path src --include "*.py" --limit 2'))
    assert result.prompt is None and result.handled
    report = json.loads(capsys.readouterr().out)
    assert report["files"]["returned_files"] == 1
    assert report["content"]["returned_matches"] == 2
    assert report["content"]["truncated"]
    assert "--path" in report["next_query"]
    assert "should not be searched" not in str(report)
    result = asyncio.run(controller.dispatch("/teleport no-match-anywhere"))
    report = json.loads(capsys.readouterr().out)
    assert report["files"]["returned_files"] == report["content"]["returned_matches"] == 0


def test_debug_tool_call_matches_latest_id_and_reports_missing(tmp_path):
    from box_agent.cli_commands import last_tool_call
    from box_agent.schema import Message, ToolCall, FunctionCall

    controller, _ = _controller(tmp_path)
    calls = [ToolCall(id=value, type="function", function=FunctionCall(name="read_file", arguments={"path": value}))
             for value in ("old", "latest")]
    controller.session.agent.messages = [
        Message(role="assistant", content="", tool_calls=calls),
        Message(role="tool", content="latest failed", tool_call_id="latest", name="read_file"),
        Message(role="tool", content="old succeeded", tool_call_id="old", name="read_file"),
    ]
    controller.session.agent.session_log = SimpleNamespace(events=[
        {"type": "tool/result", "seq": 1, "data": {"message": {"tool_call_id": "latest"},
            "result": {"success": False, "error": "file unavailable", "rawOutput": None}}},
    ])
    report = last_tool_call(controller.session)
    assert report["call_id"] == "latest" and report["arguments"] == {"path": "latest"}
    assert report["status"] == "error" and report["output"] == "latest failed"
    controller.session.agent.messages.pop(1)
    report = last_tool_call(controller.session)
    assert report["status"] == "missing" and report["output"] is None
    controller.session.agent.messages.insert(0, Message(role="tool", content="previous run reused ID",
                                                        tool_call_id="latest", name="read_file"))
    assert last_tool_call(controller.session)["status"] == "missing"


@pytest.mark.parametrize("command", ["/pr", "/issue"])
def test_remote_collaboration_commands_create_actual_draft_tasks(tmp_path, command):
    controller, _ = _controller(tmp_path)
    result = asyncio.run(controller.dispatch(command + " investigate the parser failure"))
    assert result.prompt and "investigate the parser failure" in result.prompt
    assert "Save the completed draft as a Markdown file" in result.prompt
    assert "unless the user explicitly requests that separate action" in result.prompt


def test_workspace_switch_creates_a_new_session_after_resolving_target_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    controller, writes = _controller(tmp_path)
    destination = tmp_path / "other project"
    (destination / ".box-agent").mkdir(parents=True)
    (destination / ".box-agent" / "settings.json").write_text('{"agent":"codex","auto_compact":false}')
    result = asyncio.run(controller.dispatch('/workspace "other project"'))
    assert result.workspace == destination and result.resume != controller.session_id
    assert controller.workspace == tmp_path and not writes


def test_windows_command_paths_preserve_backslashes_and_quoted_spaces(monkeypatch):
    import box_agent.cli_commands as commands

    monkeypatch.setattr(commands, "os", SimpleNamespace(name="nt"))
    assert commands.split_command_arguments(r'"C:\Users\Example\my project" --scope project') == [
        r"C:\Users\Example\my project", "--scope", "project",
    ]
    assert commands.split_command_arguments(r'C:\projects\workspace') == [r'C:\projects\workspace']


def test_workspace_switch_rejects_project_permission_escalation_before_closing(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    controller, writes = _controller(tmp_path)
    destination = tmp_path / "untrusted"
    (destination / ".box-agent").mkdir(parents=True)
    (destination / ".box-agent" / "settings.json").write_text('{"permission_mode":"full"}')
    with pytest.raises(ValueError):
        asyncio.run(controller.dispatch("/workspace untrusted"))
    assert not writes


def test_session_recycle_restore_and_confirmed_purge_use_native_service(tmp_path):
    from box_agent.session_control import SessionService
    from box_agent.session_log import SessionLog

    controller, _ = _controller(tmp_path)
    controller.sessions = SessionService(tmp_path / "sessions")
    log = SessionLog.create(controller.sessions.root, session_id="archived", cwd=tmp_path)
    log.close()
    decisions = iter([None, "purge"])

    async def choose(title, options, current):
        assert current == "cancel" and "archived" in options[1][1]
        return next(decisions)

    controller.terminal = SimpleNamespace(choose=choose)

    async def exercise():
        await controller.dispatch("/session delete archived")
        assert not controller.sessions.exists("archived")
        assert controller.sessions.exists("archived", include_deleted=True)
        await controller.dispatch("/session restore archived")
        assert Path(controller.sessions.info("archived").cwd) == tmp_path
        await controller.dispatch("/session delete archived")
        await controller.dispatch("/session purge archived")
        assert controller.sessions.exists("archived", include_deleted=True)
        await controller.dispatch("/session purge archived")
        assert not controller.sessions.exists("archived", include_deleted=True)

    asyncio.run(exercise())


def test_session_delete_cannot_remove_current_writer(tmp_path):
    from box_agent.session_control import SessionService
    from box_agent.session_log import SessionLog

    controller, _ = _controller(tmp_path)
    controller.sessions = SessionService(tmp_path / "sessions")
    log = SessionLog.create(controller.sessions.root, session_id=controller.session_id, cwd=tmp_path)
    controller.session.agent.session_log = log
    try:
        with pytest.raises(RuntimeError):
            asyncio.run(controller.dispatch("/session delete " + controller.session_id))
        assert controller.sessions.info(controller.session_id).session_id == controller.session_id
    finally:
        log.close()


@pytest.mark.asyncio
async def test_model_command_uses_choose_model_for_effort_and_save_default(tmp_path, monkeypatch):
    import box_agent.terminal_models as models
    from box_agent.cli_input import ModelSelection
    from tests.test_terminal_models import make_session

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    controller, writes = _controller(tmp_path)
    session, raw = make_session(tmp_path / "state")
    controller.session = session
    controller.settings = replace(controller.settings, model="gpt-5", effort="medium")
    monkeypatch.setattr(models, "model_options", lambda *args: [
        {"id": "gpt-5", "label": "gpt-5", "selected": True, "profile_revision": None},
        {"id": "gpt-4o", "label": "gpt-4o", "selected": False, "profile_revision": None},
    ])
    recorded_calls = []

    async def choose_save_default(title, values, *, current=None, effort_options=None, current_effort=None):
        recorded_calls.append((title, values, current, effort_options, current_effort))
        return ModelSelection(value="0", effort="high", save_default=True)

    controller.terminal = SimpleNamespace(choose_model=choose_save_default)
    try:
        await controller.dispatch("/model")
        assert recorded_calls[0][0] == "Model"
        assert ("high", "high") in recorded_calls[0][3]["0"]
        assert recorded_calls[0][4]["0"] == "medium"
        assert session.config.llm.model == "gpt-5"
        assert session.reasoning_effort == "high"
        assert controller.settings.effort == "high"
        saved = json.loads((tmp_path / "state" / "settings.json").read_text(encoding="utf-8"))
        assert saved["model"] == "gpt-5"
        assert saved["effort"] == "high"

        async def choose_session_only(title, values, *, current=None, effort_options=None, current_effort=None):
            return ModelSelection(value="1", effort="low", save_default=False)

        controller.terminal = SimpleNamespace(choose_model=choose_session_only)
        await controller.dispatch("/model")
        assert session.config.llm.model == "gpt-4o"
        assert session.reasoning_effort == "low"
        assert controller.settings.model == "gpt-4o"
        assert controller.settings.effort == "low"
        assert writes[-1] == {"model": "gpt-4o", "model_profile_revision": None, "effort": "low"}
        # 仅本会话选择不覆盖用户默认设置文件
        saved_after = json.loads((tmp_path / "state" / "settings.json").read_text(encoding="utf-8"))
        assert saved_after["model"] == "gpt-5"
        assert saved_after["effort"] == "high"
    finally:
        await raw.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [False, True])
async def test_effort_command_uses_horizontal_selector_and_saves_default(tmp_path, monkeypatch, enabled):
    import box_agent.cli_commands as commands
    from box_agent.cli_input import ModelSelection
    from tests.test_terminal_models import make_session

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    controller, _ = _controller(tmp_path)
    session, raw = make_session(tmp_path / "state")
    controller.session = session
    monkeypatch.setattr(commands, "interactive_panels", lambda: True)
    recorded = []
    selections = iter([
        ModelSelection(value="high", save_default=True),
        ModelSelection(value="low", save_default=False),
    ])

    async def choose_effort(title, values, *, current=None):
        recorded.append((title, values, current))
        return next(selections)

    controller.terminal = SimpleNamespace(input_mode="modern", choose_effort=choose_effort)
    controller.settings = CLISettings(enable_default_effort=enabled)
    try:
        await controller.dispatch("/effort")
        title, values, current = recorded[0]
        assert title == "Reasoning effort"
        assert (("default", "Provider default") in values) is enabled
        assert ("high", "high") in values
        assert current == "high"
        assert session.reasoning_effort == "high"
        assert controller.settings.effort == "high"
        assert _saved_settings(tmp_path)["effort"] == "high"

        # s：只用于本会话，不覆盖用户默认设置
        await controller.dispatch("/effort")
        assert recorded[1][2] == "high"
        assert session.reasoning_effort == "low"
        assert controller.settings.effort == "low"
        assert _saved_settings(tmp_path)["effort"] == "high"
    finally:
        await raw.aclose()


@pytest.mark.asyncio
async def test_effort_command_keeps_list_picker_outside_interactive_terminals(tmp_path, monkeypatch):
    import box_agent.cli_commands as commands
    from tests.test_terminal_models import make_session

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    controller, _ = _controller(tmp_path)
    session, raw = make_session(tmp_path / "state")
    controller.session = session
    monkeypatch.setattr(commands, "interactive_panels", lambda: False)
    terminal = _PanelTerminal(choice="medium")
    controller.terminal = terminal
    try:
        await controller.dispatch("/effort")
        title, values, current = terminal.choices[0]
        assert title == "Reasoning effort" and current == "default"
        assert ("default", "Provider default") not in values
        assert session.reasoning_effort == "medium"
        assert not (tmp_path / "state" / "settings.json").exists()
    finally:
        await raw.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [False, True])
async def test_model_command_lists_gateway_catalog_and_switches_catalog_only_model(tmp_path, monkeypatch, enabled):
    from box_agent.cli_input import ModelSelection
    from tests.test_terminal_models import catalog_gateway, catalog_payload, gateway_session

    payload = catalog_payload()
    payload["data"]["categories"][1]["models"][0]["params"]["raccoon_thinking"] = {
        "supported": True, "can_disable": True, "default_level": "off",
        "display_levels": [{"value": "level_1", "label": "Light"}],
    }
    with catalog_gateway(payload) as gateway:
        controller, writes = _controller(tmp_path)
        session, raw = gateway_session(tmp_path / "state", gateway, monkeypatch)
        controller.session = session
        controller.settings = CLISettings(enable_default_effort=enabled)
        recorded = []

        async def choose_model(title, values, *, current=None, effort_options=None, current_effort=None):
            recorded.append((title, values, current, effort_options, current_effort))
            return ModelSelection(value="2", effort="level_5", save_default=False)

        controller.terminal = SimpleNamespace(choose_model=choose_model)
        try:
            assert controller.choices("/model") == []
            await controller.dispatch("/model")
            assert recorded[0][0] == "Model" and recorded[0][2] == "0"
            assert recorded[0][1] == [
                ("0", "fixture-retired ✔"), ("1", "Fixture Chat A - fixture-chat-a"), ("2", "Fixture Chat B - fixture-chat-b")]
            defaults = [("default", "Provider default")] if enabled else []
            assert recorded[0][3] == {
                "1": [*defaults, ("off", "Off"), ("level_1", "Light")],
                "2": [*defaults, ("level_1", "Minimal"), ("level_5", "Deep")],
            }
            assert len(gateway.requests) == 1
            assert session.config.llm.model == "fixture-chat-b"
            assert session.raccoon_thinking_level == "level_5"
            assert controller.choices("/model") == ["fixture-chat-a", "fixture-chat-b"]
            assert writes[-1] == {"model": "fixture-chat-b", "model_profile_revision": None, "effort": "level_5"}

            # 目录撤回当前模型的全部档位时，确认原行也应清除旧值，而非报不支持。
            payload["data"]["categories"][1]["models"][1]["params"] = {}

            async def confirm_current(title, values, *, current, effort_options, current_effort):
                assert current == "1" and current not in effort_options
                return ModelSelection(value=current, effort=None, save_default=False)

            controller.terminal.choose_model = confirm_current
            await controller.dispatch("/model")
            assert session.raccoon_thinking_level is None
            assert controller.choices("/effort") == (["default"] if enabled else [])
            assert writes[-1] == {"model": "fixture-chat-b", "model_profile_revision": None, "effort": None}
        finally:
            await raw.aclose()


@pytest.mark.asyncio
async def test_model_command_reports_catalog_failure_without_local_list(tmp_path, monkeypatch):
    from tests.test_terminal_models import catalog_gateway, catalog_payload, gateway_session

    with catalog_gateway(catalog_payload(), status=503) as gateway:
        controller, _ = _controller(tmp_path)
        session, raw = gateway_session(tmp_path / "state", gateway, monkeypatch)
        controller.session = session
        controller.terminal = SimpleNamespace(
            choose_model=lambda *args, **kwargs: pytest.fail("the picker must not open without a catalog"))
        try:
            with pytest.raises(ValueError, match="HTTP 503"):
                await controller.dispatch("/model")
            assert controller.choices("/model") == []
        finally:
            await raw.aclose()


@pytest.mark.asyncio
async def test_concurrent_cycle_permission_mode_advances_two_steps_using_session_mode(tmp_path, monkeypatch):
    import box_agent.cli_commands as cli_commands

    session = SimpleNamespace(
        permission_mode="default",
        agent=SimpleNamespace(workspace_dir=str(tmp_path), session_log=object()),
        config=SimpleNamespace(llm=SimpleNamespace(model="fixture")),
    )
    controller = CommandController(
        session=session,
        workspace=tmp_path,
        settings=CLISettings(permission_mode="default"),
        terminal=SimpleNamespace(),
        renderer=SimpleNamespace(usage={}, verbose=False),
        config_path=tmp_path / "config.yaml",
        session_id="session-cycle",
    )
    monkeypatch.setattr(cli_commands, "_cyclable_permission_modes", lambda _sess: ["default", "acceptEdits", "plan"])

    first_committed_session = asyncio.Event()
    release_first = asyncio.Event()
    requested_modes: list[str] = []

    async def delayed_switch(sess, mode: str, *, _on_committed=None):
        requested_modes.append(mode)
        sess.permission_mode = mode
        if len(requested_modes) == 1:
            first_committed_session.set()
            await release_first.wait()
        else:
            await asyncio.sleep(0.01)
        if _on_committed is not None:
            _on_committed({"permission_mode": mode})
        return {"permission_mode": mode}

    monkeypatch.setattr(cli_commands, "switch_permission_mode", delayed_switch)

    first_task = asyncio.create_task(controller.cycle_permission_mode())
    await asyncio.wait_for(first_committed_session.wait(), timeout=2)
    # 在 session 已更新但 settings 尚未更新的提交窗口内触发第二次切换
    assert controller.settings.permission_mode == "default"
    second_task = asyncio.create_task(controller.cycle_permission_mode())
    await asyncio.sleep(0.02)
    assert requested_modes == ["acceptEdits"]

    release_first.set()
    first_result, second_result = await asyncio.gather(first_task, second_task)
    assert (first_result, second_result) == ("acceptEdits", "plan")
    assert requested_modes == ["acceptEdits", "plan"]
    assert session.permission_mode == "plan"
    assert controller.settings.permission_mode == "plan"

    # settings 落后于 session 权威模式时，以 session.permission_mode 为准
    controller.settings = CLISettings(permission_mode="default")
    assert await controller.cycle_permission_mode() == "default"
    assert session.permission_mode == "default"
    assert controller.settings.permission_mode == "default"

    # 切换失败时异常上抛且释放锁，不影响后续切换
    async def failing_once(sess, mode: str, *, _on_committed=None):
        raise RuntimeError("switch failed")

    monkeypatch.setattr(cli_commands, "switch_permission_mode", failing_once)
    with pytest.raises(RuntimeError, match="switch failed"):
        await controller.cycle_permission_mode()
    assert session.permission_mode == "default"
    assert controller.settings.permission_mode == "default"

    monkeypatch.setattr(cli_commands, "switch_permission_mode", delayed_switch)
    assert await controller.cycle_permission_mode() == "acceptEdits"
    assert session.permission_mode == "acceptEdits"
    assert controller.settings.permission_mode == "acceptEdits"


def test_during_run_rejects_shell_command_without_queuing(tmp_path, capsys):
    controller, _ = _controller(tmp_path)
    controller.session.run_handle = SimpleNamespace()

    asyncio.run(controller.during_run("!ls"))

    assert controller.queued == []
    assert "Wait for the current run to finish before running shell commands." in capsys.readouterr().out


class _PanelTerminal:
    """面板终端替身：show_panel 依次返回预设结果，choose 依次返回预设选择。"""

    input_mode = "modern"

    def __init__(self, panel_results=(), *, choice=None, choices=(), columns: int = 80) -> None:
        self.panel_results = list(panel_results)
        self.choice = choice
        self.choice_results = list(choices)
        self.panels = []
        self.choices = []
        self.themes = []
        self.editor_modes = []
        self.restored_drafts = []
        self._columns = columns

    async def show_panel(self, title, tabs, *, initial: int = 0):
        self.panels.append((title, tabs, initial))
        return self.panel_results.pop(0) if self.panel_results else None

    async def wait_for_interrupt(self):
        await asyncio.Event().wait()

    async def choose(self, title, values, current=None):
        self.choices.append((title, values, current))
        return self.choice_results.pop(0) if self.choice_results else self.choice

    def set_theme(self, theme) -> None:
        self.themes.append(theme)

    def set_editor_mode(self, mode) -> None:
        self.editor_modes.append(mode)

    def restore_draft(self, draft) -> None:
        self.restored_drafts.append(draft)

    def columns(self) -> int:
        return self._columns


def _panel_controller(tmp_path, monkeypatch, terminal):
    import box_agent.cli_commands as cli_commands
    import box_agent.terminal_mcp as terminal_mcp
    from box_agent.cli_panels import UsageAccumulator

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(cli_commands, "interactive_panels", lambda: True)
    monkeypatch.setattr(terminal_mcp, "mcp_status", lambda config: [
        {"name": "docs", "state": "connected", "tool_count": 2}])
    controller, writes = _controller(tmp_path)
    controller.usage = UsageAccumulator()
    controller.terminal = terminal
    controller.session.agent.tools = {}
    controller.session.config.llm.provider = "openai"
    controller.renderer.set_theme = lambda theme: None
    return controller, writes


def _saved_settings(tmp_path) -> dict:
    return json.loads((tmp_path / "state" / "settings.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("command, tab", [
    ("/status", 0), ("/info", 0), ("/config", 1), ("/settings", 1), ("/usage", 2), ("/cost", 2),
    ("/stats", 3),
])
def test_panel_commands_open_the_matching_tab(tmp_path, monkeypatch, command, tab):
    terminal = _PanelTerminal()
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)

    asyncio.run(controller.dispatch(command))

    title, tabs, initial = terminal.panels[0]
    assert (title, initial) == ("Settings", tab)
    assert [item.title for item in tabs] == ["Status", "Config", "Usage", "Stats"]
    if tab == 0:
        assert "Session ID: session-1" in tabs[0].lines
        assert "Provider: openai" in tabs[0].lines
        assert "MCP server: docs · connected · 2 tools" in tabs[0].lines
        assert "Settings files: none" in tabs[0].lines
    elif tab == 1:
        assert ("theme", "theme  auto") in tabs[1].values
    elif tab == 3:
        assert tabs[3].lines == ["No stats yet"]
    else:
        assert tabs[2].lines == [
            "Session total: input 0 · output 0 · cache read not reported",
            "Last response: no response yet",
        ]


@pytest.mark.asyncio
async def test_todo_switch_persists_and_reloads_only_for_an_effective_change(tmp_path, monkeypatch):
    terminal = _PanelTerminal([(1, "enable_todo"), None])
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    with pytest.raises(ValueError, match="/config set enable_todo true"):
        await controller.dispatch("/todos add example")
    controller.session.agent.restored_todos = [{"task": "existing", "status": "pending"}]
    await controller.sync_todos()
    assert controller.todo_snapshot() == controller.session.agent.restored_todos
    outcome = await controller.dispatch("/config")
    assert outcome.resume == "session-1" and outcome.reload_tools
    assert ("enable_todo", "启用Todo工具  on") in terminal.panels[1][1][1].values
    assert _saved_settings(tmp_path)["enable_todo"] is True
    assert not (await controller.dispatch("/config set enable_todo true")).resume
    outcome = await controller.dispatch("/settings set enable_todo false")
    assert outcome.resume == "session-1" and outcome.reload_tools
    assert _saved_settings(tmp_path)["enable_todo"] is False
    controller.terminal = _PanelTerminal([(1, "enable_todo"), (1, "enable_todo"), None])
    assert not (await controller.dispatch("/status")).resume


@pytest.mark.asyncio
async def test_settings_arrow_changes_preserve_editors_and_use_existing_savers(tmp_path, monkeypatch):
    from prompt_toolkit.input import create_pipe_input

    from tests.test_cli_selector import make_terminal, record_frames, wait_for_frame

    frames = record_frames(monkeypatch)
    with create_pipe_input() as pipe:
        terminal = make_terminal(tmp_path, pipe)
        controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
        pending = asyncio.create_task(controller.dispatch("/config"))
        await wait_for_frame(frames, lambda text: "theme  ◂ auto ▸" in text)
        pipe.send_text("theme")
        await wait_for_frame(frames, lambda text: "❯ 1. theme  ◂ auto ▸" in text and "Filter: theme" in text)
        pipe.send_text("\x1b[C")
        await wait_for_frame(frames, lambda text: "❯ 1. theme  ◂ dark ▸" in text and "Filter: theme" in text)
        pipe.send_text("\x1b[D")
        await wait_for_frame(frames, lambda text: "❯ 1. theme  ◂ auto ▸" in text and "Filter: theme" in text)
        pipe.send_text("\r")
        await wait_for_frame(frames, lambda text: text.splitlines()[1] == "Theme")
        pipe.send_text("\x1b[B\r")
        await wait_for_frame(frames, lambda text: "❯ 1. theme  ◂ dark ▸" in text and "Filter: theme" in text)
        pipe.send_text("\x7f" * len("theme") + "reduce_test_tasks")
        await wait_for_frame(frames, lambda text: "❯ 1. 减少测试任务  ◂ off ▸" in text)
        pipe.send_text("\r")
        await wait_for_frame(frames, lambda text: "❯ 1. 减少测试任务  ◂ on ▸" in text)
        pipe.send_text("\x1b")
        outcome = await asyncio.wait_for(pending, 3)
    assert outcome.reload_tools and outcome.resume == "session-1"
    assert _saved_settings(tmp_path) == {"theme": "dark", "reduce_test_tasks": True}


@pytest.mark.asyncio
async def test_default_permission_inline_cycle_keeps_confirmation(tmp_path, monkeypatch):
    from box_agent.cli_settings import save_settings

    terminal = _PanelTerminal(choices=["cancel", "save", "cancel", "save"])
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    save_settings({"permission_mode": "plan"}, workspace=tmp_path)
    await controller._change_config("default_permission_mode", direction=1)
    assert "绕过文件" in terminal.choices[-1][0]
    assert _saved_settings(tmp_path)["permission_mode"] == "plan"
    await controller._change_config("default_permission_mode", direction=1)
    assert _saved_settings(tmp_path)["permission_mode"] == "full"
    await controller._change_config("default_permission_mode", direction=1)
    assert "移除用户覆盖" in terminal.choices[-1][0]
    assert _saved_settings(tmp_path)["permission_mode"] == "full"
    await controller._change_config("default_permission_mode", direction=1)
    assert "permission_mode" not in _saved_settings(tmp_path)
    assert controller.settings.permission_mode == "default"  # 不修改当前会话


@pytest.mark.asyncio
async def test_logging_switch_is_live_and_only_prompt_changes_reload(tmp_path, monkeypatch):
    terminal = _PanelTerminal([(1, "enable_enhanced_logging"), None])
    controller, writes = _panel_controller(tmp_path, monkeypatch, terminal)
    controller.session._terminal_todo_allowed = False
    assert not (await controller.dispatch("/config")).resume
    assert ("enable_enhanced_logging", "启用增强日志  off") in terminal.panels[-1][1][1].values
    assert not controller.session._terminal_settings.enable_enhanced_logging
    assert not (await controller.dispatch("/settings set enable_enhanced_logging true")).resume
    assert controller.session._terminal_settings.enable_enhanced_logging
    controller.terminal = _PanelTerminal([(1, "reduce_test_tasks"), None])
    outcome = await controller.dispatch("/config")
    assert outcome.resume == "session-1" and outcome.reload_tools
    assert ("reduce_test_tasks", "减少测试任务  on") in controller.terminal.panels[-1][1][1].values
    assert not (await controller.dispatch("/config set reduce_test_tasks true")).resume
    assert (await controller.dispatch("/config set reduce_test_tasks false")).reload_tools
    assert _saved_settings(tmp_path) == {"enable_enhanced_logging": True, "reduce_test_tasks": False}
    assert writes == []


@pytest.mark.asyncio
async def test_todo_switch_explains_host_restriction_and_rolls_back(tmp_path, monkeypatch):
    terminal = _PanelTerminal([(1, "enable_todo")])
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    controller.session._terminal_todo_allowed = False
    with pytest.raises(ValueError, match="tools.enable_todo"):
        await controller.dispatch("/config")
    assert not controller.settings.enable_todo
    assert not (tmp_path / "state" / "settings.json").exists()


def test_config_toggle_saves_user_settings_and_reopens_on_config(tmp_path, monkeypatch):
    terminal = _PanelTerminal([(1, "verbose"), None])
    controller, writes = _panel_controller(tmp_path, monkeypatch, terminal)

    asyncio.run(controller.dispatch("/config"))

    assert len(terminal.panels) == 2 and [call[2] for call in terminal.panels] == [1, 1]
    assert controller.settings.verbose is True and controller.renderer.verbose is True
    assert writes[-1] == {"verbose": True}
    assert _saved_settings(tmp_path)["verbose"] is True
    assert ("verbose", "verbose  on") in terminal.panels[1][1][1].values


@pytest.mark.asyncio
@pytest.mark.parametrize("saved", [None, "default", "high"])
async def test_default_effort_toggle_only_changes_picker_options(tmp_path, monkeypatch, saved):
    from box_agent import terminal_models
    from box_agent.cli_settings import load_settings, save_settings

    terminal = _PanelTerminal([(1, "effort"), (1, "enable_default_effort"), (1, "effort"), None])
    terminal.choose_effort = AsyncMock(return_value=None)
    controller, writes = _panel_controller(tmp_path, monkeypatch, terminal)
    save_settings({"effort": saved}, workspace=tmp_path)
    controller.settings = load_settings(tmp_path)
    monkeypatch.setattr(terminal_models, "ensure_effort_catalog", AsyncMock())
    monkeypatch.setattr(terminal_models, "effort_options", lambda _: [
        {"id": "high", "label": "High", "source": "native_provider_parameters",
         "effective": {"reasoning_effort": "high"}},
    ])
    await controller.dispatch("/config")
    assert ("enable_default_effort", "启用默认effort  off") in terminal.panels[0][1][1].values
    assert ("enable_default_effort", "启用默认effort  on") in terminal.panels[-1][1][1].values
    assert terminal.choices == []
    assert terminal.choose_effort.await_args_list == [
        call("Reasoning effort", [("high", "High")], current="high"),
        call("Reasoning effort", [("default", "Provider default"), ("high", "High")], current=saved or "high"),
    ]
    assert writes == [{"enable_default_effort": True}]
    assert controller.settings == load_settings(tmp_path) == CLISettings(effort=saved, enable_default_effort=True)
    await controller.dispatch("/settings set enable_default_effort false")
    assert controller.settings == load_settings(tmp_path) == CLISettings(effort=saved)
    assert _saved_settings(tmp_path) == {"effort": saved, "enable_default_effort": False}


@pytest.mark.asyncio
async def test_config_effort_hidden_default_saves_middle_tier_on_enter(tmp_path, monkeypatch):
    from prompt_toolkit.input import create_pipe_input

    from tests.test_cli_selector import focused, make_terminal, record_effort_frames, wait_for_frame
    from tests.test_terminal_models import make_session

    frames = record_effort_frames(monkeypatch)
    with create_pipe_input() as pipe:
        terminal = make_terminal(tmp_path, pipe, columns=32)
        controller, writes = _panel_controller(tmp_path, monkeypatch, terminal)
        session, raw = make_session(tmp_path / "state")
        controller.session = session
        try:
            for keys in ("\x1b", "\r", "\x1b[C\r"):
                frames.clear()
                pending = asyncio.create_task(controller._change_config("effort"))
                await wait_for_frame(frames, lambda frame: "Reasoning effort" in frame)
                assert focused(frames[-1], "high")
                pipe.send_text(keys)
                await asyncio.wait_for(pending, 2)
                if keys == "\x1b":
                    assert not writes and session.reasoning_effort is None
                    assert not (tmp_path / "state" / "settings.json").exists()
                else:
                    expected = "high" if keys == "\r" else "xhigh"
                    assert _saved_settings(tmp_path)["effort"] == session.reasoning_effort == expected
        finally:
            await raw.aclose()


@pytest.mark.asyncio
async def test_hidden_default_handles_empty_and_single_effort_without_fabricating_choices(tmp_path, monkeypatch, capsys):
    from box_agent import terminal_models
    from tests.test_terminal_models import make_session

    terminal = _PanelTerminal()
    terminal.choose_effort = AsyncMock(return_value=None)
    controller, writes = _panel_controller(tmp_path, monkeypatch, terminal)
    session, raw = make_session(tmp_path / "state")
    controller.session = session
    try:
        high = next(item for item in terminal_models.effort_options(session) if item["id"] == "high")
        monkeypatch.setattr(terminal_models, "effort_options", lambda _: [])
        await controller.dispatch("/effort")
        await controller._change_config("effort")
        terminal.choose_effort.assert_not_called()
        assert terminal.choices == [] and writes == []
        output = capsys.readouterr().out
        assert "no declared adjustable effort" in output and "provider default" not in output
        monkeypatch.setattr(terminal_models, "effort_options", lambda _: [high])
        await controller.dispatch("/effort")
        terminal.choose_effort.assert_awaited_once_with("Reasoning effort", [("high", "high")], current="high")
        assert not capsys.readouterr().out and not writes
        # 手动输入仍可恢复默认，开关不能影响请求校验。
        await controller.dispatch("/effort high")
        assert session.reasoning_effort == "high"
        await controller.dispatch("/effort default")
        assert session.reasoning_effort is None
    finally:
        await raw.aclose()


def test_config_enum_opens_selector_and_escape_keeps_value(tmp_path, monkeypatch):
    terminal = _PanelTerminal([(1, "theme")], choice="dark")
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)

    asyncio.run(controller.dispatch("/config"))

    assert terminal.choices == [("Theme", [("auto", "auto"), ("dark", "dark"), ("light", "light"),
                                           ("plain", "plain")], "auto")]
    assert controller.settings.theme == "dark" and terminal.themes == ["dark"]
    assert _saved_settings(tmp_path)["theme"] == "dark"

    cancelled = _PanelTerminal([(1, "theme")], choice=None)
    other, _ = _panel_controller(tmp_path / "other", monkeypatch, cancelled)
    asyncio.run(other.dispatch("/config"))
    assert other.settings.theme == "auto" and cancelled.themes == []
    assert not (tmp_path / "other" / "state" / "settings.json").exists()


def test_config_model_enters_the_model_selector(tmp_path, monkeypatch):
    import box_agent.terminal_models as models

    recorded = []

    async def choose_model(title, values, *, current=None, effort_options=None, current_effort=None):
        recorded.append(title)
        return None

    terminal = _PanelTerminal([(1, "model")])
    terminal.choose_model = choose_model
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    monkeypatch.setattr(models, "uses_model_catalog", lambda session: False)
    monkeypatch.setattr(models, "model_options", lambda config, session: [
        {"id": "first", "label": "first", "selected": True}])
    monkeypatch.setattr(models, "model_picker_efforts", AsyncMock(return_value={}))

    asyncio.run(controller.dispatch("/config"))

    assert recorded == ["Model"] and len(terminal.panels) == 2


def test_theme_selector_applies_and_saves_or_keeps_on_escape(tmp_path, monkeypatch):
    terminal = _PanelTerminal(choice="plain")
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)

    asyncio.run(controller.dispatch("/theme"))

    assert terminal.choices == [("Theme", [("auto", "auto ✔"), ("dark", "dark"), ("light", "light"),
                                           ("plain", "plain")], "auto")]
    assert controller.settings.theme == "plain" and terminal.themes == ["plain"]
    assert _saved_settings(tmp_path)["theme"] == "plain"

    cancelled = _PanelTerminal(choice=None)
    other, _ = _panel_controller(tmp_path / "other", monkeypatch, cancelled)
    asyncio.run(other.dispatch("/theme"))
    assert other.settings.theme == "auto" and cancelled.themes == []
    assert not (tmp_path / "other" / "state" / "settings.json").exists()


def test_context_grid_reports_model_limit_and_categories(tmp_path, monkeypatch, capsys):
    import box_agent.context_control as context_control

    monkeypatch.setenv("NO_COLOR", "1")
    terminal = _PanelTerminal()
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    controller.registry = SimpleNamespace(list=lambda: [SimpleNamespace(name="my-sample-agent")])
    monkeypatch.setattr(context_control, "context_breakdown", lambda session, *, details: {
        "input_limit": 1000, "system_prompt": 100, "tool_definitions": 100, "messages": 100,
        "auto_compact_reserve": 200, "free": 500})

    asyncio.run(controller.dispatch("/context"))

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "  ⎿  Context usage"
    assert lines[1][27:] == "first"
    assert lines[3][27:] == "300/1k tokens (30%)"
    assert lines[6].endswith("⛁ System prompt: 100 (10%)")
    assert lines[-1].strip() == "/context all to expand"
    assert "my-sample-agent" not in "".join(lines)
    asyncio.run(controller.dispatch("/context all"))
    expanded = capsys.readouterr().out
    assert "my-sample-agent" in expanded and "/context all to expand" not in expanded
    assert terminal.panels == []


@pytest.mark.parametrize(("choice", "saved"), [(None, None), ("auto", None), ("100000", 100_000)])
def test_autocompact_routes_choices_to_current_model(tmp_path, monkeypatch, capsys, choice, saved):
    import box_agent.context_control as context_control
    import box_agent.terminal_models as models

    terminal = _PanelTerminal()
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    options = {"choices": [100_000, 128_000], "custom": False, "window": 128_000, "default": 128_000}
    terminal.choose_autocompact = AsyncMock(return_value=choice)
    load = AsyncMock()
    apply = AsyncMock(return_value={**options, "window": saved or 128_000})
    monkeypatch.setattr(models, "ensure_context_window", load)
    monkeypatch.setattr(context_control, "autocompact_options", lambda session: options)
    monkeypatch.setattr(context_control, "set_autocompact_window", apply)

    asyncio.run(controller.dispatch("/autocompact"))
    load.assert_awaited_once_with(controller.session)
    terminal.choose_autocompact.assert_awaited_once_with("first", options)
    if choice is None:
        apply.assert_not_awaited()
        assert not capsys.readouterr().out
    else:
        apply.assert_awaited_once_with(controller.session, saved)
        assert ("auto (128k)" if saved is None else "100k tokens") in capsys.readouterr().out


def test_context_arguments_keep_text_output_in_interactive_terminal(tmp_path, monkeypatch, capsys):
    import box_agent.context_control as context_control

    terminal = _PanelTerminal()
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    applied = []

    async def apply_setting(key, value):
        applied.append((key, value))

    controller.apply_setting = apply_setting
    monkeypatch.setattr(context_control, "context_status", lambda session: {"estimated_tokens": 12})

    asyncio.run(controller.dispatch("/context threshold 0.8"))

    assert applied == [("compact_threshold", 0.8)]
    assert json.loads(capsys.readouterr().out) == {"estimated_tokens": 12}


def test_cache_keeps_reported_usage_output_in_interactive_terminal(tmp_path, monkeypatch, capsys):
    import box_agent.context_control as context_control

    terminal = _PanelTerminal()
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    controller.renderer.usage = {"prompt_tokens": 5}
    monkeypatch.setattr(context_control, "context_status",
                        lambda session: {"estimated_tokens": 12, "usage": {"prompt_tokens": 7}})

    asyncio.run(controller.dispatch("/cache"))

    assert json.loads(capsys.readouterr().out) == {
        "usage": {"prompt_tokens": 7}, "last_response": {"prompt_tokens": 5},
        "cost": None, "cost_note": "The configured provider has not supplied a price catalog.",
    }
    assert terminal.panels == []


def test_non_interactive_commands_keep_text_output(tmp_path, monkeypatch, capsys):
    import box_agent.cli_commands as cli_commands
    import box_agent.context_control as context_control

    monkeypatch.setattr(cli_commands, "interactive_panels", lambda: False)
    terminal = _PanelTerminal(choice="dark")
    controller, _ = _controller(tmp_path)
    controller.terminal = terminal
    controller.session.agent.tools = {}
    monkeypatch.setattr(context_control, "context_status", lambda session: {"estimated_tokens": 12})

    asyncio.run(controller.dispatch("/status"))
    status = json.loads(capsys.readouterr().out)
    assert status["session_id"] == "session-1" and status["estimated_tokens"] == 12

    asyncio.run(controller.dispatch("/config"))
    assert json.loads(capsys.readouterr().out) == declared_values(CLISettings())

    asyncio.run(controller.dispatch("/usage"))
    assert json.loads(capsys.readouterr().out)["last_response"] == {}

    asyncio.run(controller.dispatch("/context"))
    assert json.loads(capsys.readouterr().out) == {"estimated_tokens": 12}

    with pytest.raises(ValueError, match="Usage: /theme"):
        asyncio.run(controller.dispatch("/theme"))
    assert terminal.panels == [] and terminal.choices == []


def test_help_panel_opens_with_general_commands_and_custom_command_tabs(tmp_path, monkeypatch):
    from box_agent import __version__

    terminal = _PanelTerminal()
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    controller.session.skill_loader = SimpleNamespace(list_skills_metadata=lambda: [
        {"name": "demo-skill", "description": "Demo skill", "broken": False},
    ])

    asyncio.run(controller.dispatch("/help"))

    title, tabs, initial = terminal.panels[0]
    assert (title, initial) == (f"Box Agent {__version__}", 0)
    assert [item.title for item in tabs] == ["general", "commands", "custom-commands"]
    assert "Shortcuts" in tabs[0].lines
    assert "/help  Commands and keyboard shortcuts" in tabs[1].lines
    assert tabs[2].lines == ["/demo-skill  Demo skill"]


def test_help_panel_lists_only_skills_callable_by_name(tmp_path, monkeypatch):
    terminal = _PanelTerminal()
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    controller.session.skill_loader = SimpleNamespace(list_skills_metadata=lambda: [
        {"name": "demo-skill", "description": "Demo skill", "broken": False, "user_visible": True},
        {"name": "internal-skill", "description": "Internal skill", "broken": False,
         "user_visible": False},
        {"name": "broken-skill", "description": "Broken skill", "broken": True, "user_visible": True},
    ])

    asyncio.run(controller.dispatch("/help"))

    title, tabs, initial = terminal.panels[0]
    assert [item.title for item in tabs] == ["general", "commands", "custom-commands"]
    assert tabs[2].lines == ["/demo-skill  Demo skill"]


@pytest.mark.parametrize("skills", [None, []])
def test_help_panel_hides_custom_commands_without_skills(tmp_path, monkeypatch, skills):
    terminal = _PanelTerminal()
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    controller.session.skill_loader = (
        None if skills is None else SimpleNamespace(list_skills_metadata=lambda: skills))

    asyncio.run(controller.dispatch("/help"))

    assert [item.title for item in terminal.panels[0][1]] == ["general", "commands"]


def test_todos_panel_lists_every_task_item(tmp_path, monkeypatch):
    terminal = _PanelTerminal()
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    controller._todos = [{"task": f"Step {index}", "status": "pending"} for index in range(6)]

    asyncio.run(controller.dispatch("/todos"))

    title, tabs, initial = terminal.panels[0]
    assert (title, initial) == ("Todos", 0)
    assert [item.title for item in tabs] == ["Todos"]
    assert tabs[0].lines == [f"☐ Step {index}" for index in range(6)]


def test_tasks_without_arguments_opens_the_background_panel(tmp_path, monkeypatch):
    import box_agent.cli_tasks_panel as tasks_panel_module

    opened = []

    async def tasks_panel(controller):
        opened.append(controller)

    monkeypatch.setattr(tasks_panel_module, "tasks_panel", tasks_panel)
    terminal = _PanelTerminal()
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    controller._todos = [{"task": "Step 0", "status": "pending"}]

    asyncio.run(controller.dispatch("/tasks"))

    assert opened == [controller]
    assert terminal.panels == []


def test_todos_and_tasks_keep_text_output_outside_interactive_terminals(tmp_path, monkeypatch, capsys):
    import box_agent.cli_commands as cli_commands
    from box_agent.tools.todo_tool import TodoReadTool, TodoStore

    monkeypatch.setattr(cli_commands, "interactive_panels", lambda: False)
    controller, _ = _controller(tmp_path)
    controller.session.agent.tools = {"todo_read": TodoReadTool(TodoStore(tmp_path / "todos.json"))}
    controller.session.agent._permission_negotiator = None
    terminal = _PanelTerminal()
    controller.terminal = terminal

    asyncio.run(controller.dispatch("/todos"))
    todos_output = capsys.readouterr().out
    asyncio.run(controller.dispatch("/tasks"))
    tasks_output = capsys.readouterr().out

    assert todos_output == tasks_output
    assert "No todo items." in todos_output
    assert terminal.panels == []

    asyncio.run(controller.dispatch("/help"))
    help_output = capsys.readouterr().out
    assert "Box Agent commands" in help_output
    # 帮助使用规范名称，/todos 作为 /tasks 的别名不单列（ui.md §6.3）
    assert "/tasks" in help_output
    assert "/todos" not in help_output
    assert terminal.panels == []


def test_rewind_without_arguments_opens_the_menu_and_restores_the_prompt(tmp_path, monkeypatch):
    import box_agent.cli_rewind as rewind_module

    opened = []

    async def rewind_menu(controller):
        opened.append(controller)
        return CommandOutcome(resume=controller.session_id), "second prompt"

    monkeypatch.setattr(rewind_module, "rewind_menu", rewind_menu)
    terminal = _PanelTerminal()
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    controller.sessions.rewind = lambda *args, **kwargs: pytest.fail("The menu decides what to rewind")

    outcome = asyncio.run(controller.dispatch("/rewind"))

    assert opened == [controller]
    assert outcome == CommandOutcome(resume="session-1")
    assert terminal.restored_drafts == ["second prompt"]


def test_rewind_menu_without_a_restored_conversation_keeps_the_input(tmp_path, monkeypatch):
    import box_agent.cli_rewind as rewind_module

    async def rewind_menu(controller):
        return CommandOutcome(), None

    monkeypatch.setattr(rewind_module, "rewind_menu", rewind_menu)
    terminal = _PanelTerminal()
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)

    assert asyncio.run(controller.dispatch("/rewind")) == CommandOutcome()
    assert terminal.restored_drafts == []


def test_rewind_with_arguments_or_outside_panels_keeps_the_text_behavior(tmp_path, monkeypatch):
    import box_agent.cli_commands as cli_commands
    import box_agent.cli_rewind as rewind_module

    async def rewind_menu(controller):
        pytest.fail("The rewind menu only opens without arguments in an interactive terminal")

    monkeypatch.setattr(rewind_module, "rewind_menu", rewind_menu)
    terminal = _PanelTerminal()
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    calls = []

    async def rewind(session, *, turns):
        calls.append(turns)

    controller.sessions.rewind = rewind

    assert asyncio.run(controller.dispatch("/rewind 2")).resume == "session-1"
    assert asyncio.run(controller.dispatch("/session rewind")).resume == "session-1"
    monkeypatch.setattr(cli_commands, "interactive_panels", lambda: False)
    assert asyncio.run(controller.dispatch("/rewind")).resume == "session-1"

    assert calls == [2, 1, 1]
    assert terminal.restored_drafts == []


def test_settings_show_get_and_set_use_the_declared_keys(tmp_path, monkeypatch, capsys):
    from box_agent.cli_settings import load_settings

    terminal = _PanelTerminal()
    controller, writes = _panel_controller(tmp_path, monkeypatch, terminal)

    asyncio.run(controller.dispatch("/settings show"))
    shown = json.loads(capsys.readouterr().out)
    assert shown["editorMode"] == "normal" and shown["preferredNotifChannel"] == "auto"
    asyncio.run(controller.dispatch("/settings get preferredNotifChannel"))
    assert json.loads(capsys.readouterr().out) == "auto"

    asyncio.run(controller.dispatch("/settings set editorMode vim"))
    capsys.readouterr()
    asyncio.run(controller.dispatch("/settings set preferredNotifChannel kitty"))
    capsys.readouterr()

    assert controller.settings.editor_mode == "vim"
    assert controller.settings.notification_channel == "kitty"
    assert terminal.editor_modes == ["vim"]
    assert writes == [{"editor_mode": "vim"}, {"notification_channel": "kitty"}]
    assert _saved_settings(tmp_path) == {"editorMode": "vim", "preferredNotifChannel": "kitty"}
    loaded = load_settings(tmp_path)
    assert loaded.editor_mode == "vim" and loaded.notification_channel == "kitty"


def test_settings_get_accepts_the_same_key_spellings_as_set(tmp_path, monkeypatch, capsys):
    terminal = _PanelTerminal()
    controller, writes = _panel_controller(tmp_path, monkeypatch, terminal)

    for key in ("editorMode", "editor_mode"):
        asyncio.run(controller.dispatch(f"/settings get {key}"))
        assert json.loads(capsys.readouterr().out) == "normal"
    for key in ("preferredNotifChannel", "notification_channel"):
        asyncio.run(controller.dispatch(f"/settings get {key}"))
        assert json.loads(capsys.readouterr().out) == "auto"
    asyncio.run(controller.dispatch("/settings get theme"))
    assert json.loads(capsys.readouterr().out) == "auto"

    with pytest.raises(ValueError, match="Unknown terminal settings: unknown"):
        asyncio.run(controller.dispatch("/settings get unknown"))

    assert writes == []


def test_settings_reject_invalid_editor_mode_and_notification_channel(tmp_path, monkeypatch):
    from box_agent.cli_settings import load_settings, settings_path

    terminal = _PanelTerminal()
    controller, writes = _panel_controller(tmp_path, monkeypatch, terminal)

    with pytest.raises(ValueError, match="editorMode must be normal or vim"):
        asyncio.run(controller.dispatch("/settings set editorMode emacs"))
    with pytest.raises(ValueError, match="preferredNotifChannel must be"):
        asyncio.run(controller.dispatch("/settings set preferredNotifChannel sms"))

    assert writes == [] and terminal.editor_modes == []
    assert not (tmp_path / "state" / "settings.json").exists()

    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"editorMode": "emacs"}', encoding="utf-8")
    with pytest.raises(ValueError, match="editorMode must be normal or vim"):
        load_settings(tmp_path)
    path.write_text('{"preferredNotifChannel": "sms"}', encoding="utf-8")
    with pytest.raises(ValueError, match="preferredNotifChannel must be"):
        load_settings(tmp_path)


def test_config_summary_model_picker_persists_and_cancels(tmp_path, monkeypatch):
    from box_agent.cli_settings import load_settings

    terminal = _PanelTerminal([(1, "summary_model"), (1, "summary_model"), None], choices=["local", None])
    controller, writes = _panel_controller(tmp_path, monkeypatch, terminal)
    controller.session.turn_active = False
    controller.session.run_handle = SimpleNamespace(is_active=False)
    asyncio.run(controller.dispatch("/config"))
    assert terminal.choices[0] == ("摘要模型", [("local", "本地摘要"), ("session", "跟随主会话")], "session")
    assert terminal.choices[1][2] == "local"
    assert ("summary_model", "摘要模型  本地摘要") in terminal.panels[-1][1][1].values
    assert controller.settings.summary_model == load_settings(tmp_path).summary_model == "local"
    assert controller.session._terminal_settings.summary_model == "local"
    assert writes == [{"summary_model": "local"}]
    assert _saved_settings(tmp_path) == {"summary_model": "local"}
    asyncio.run(controller.dispatch("/config set summary_model session"))
    assert controller.session._terminal_settings.summary_model == load_settings(tmp_path).summary_model == "session"


def test_config_compact_mode_picker_saves_and_cancel_keeps_active_choice(tmp_path, monkeypatch):
    from box_agent.cli_settings import load_settings

    terminal = _PanelTerminal([(1, "compact_mode"), (1, "compact_mode"), None], choices=["claude", None])
    controller, writes = _panel_controller(tmp_path, monkeypatch, terminal)
    controller.session.turn_active = False
    controller.session.run_handle = SimpleNamespace(is_active=False)
    controller.session.agent.token_limit = 400_000
    controller.settings = CLISettings(compact_mode="normal", auto_compact=False,
                                      compact_threshold=0.7, token_budget=120_000)
    asyncio.run(controller.dispatch("/config"))

    title, values, current = terminal.choices[0]
    assert (title, current) == ("Compact mode", "normal")
    assert [key for key, _ in values] == ["normal", "hybrid", "claude", "codex"]
    assert all("compatible" in label for _, label in values[2:])
    assert terminal.choices[1][2] == "claude"
    assert ("compact_mode", "Compact mode  claude") in terminal.panels[-1][1][1].values
    assert controller.settings.compact_mode == load_settings(tmp_path).compact_mode == "claude"
    assert writes == [{"compact_mode": "claude"}]
    assert _saved_settings(tmp_path) == {"compact_mode": "claude"}
    assert controller.session.context_policy == {
        "compact_mode": "claude", "auto_compact": False, "compact_threshold": 0.7, "token_budget": 120_000,
    }


def test_config_editor_mode_and_notifications_save_user_settings(tmp_path, monkeypatch):
    terminal = _PanelTerminal([(1, "editor_mode"), (1, "notification_channel"), None],
                              choices=["vim", "kitty"])
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)

    asyncio.run(controller.dispatch("/config"))

    assert ("editor_mode", "Editor mode  normal") in terminal.panels[0][1][1].values
    assert ("notification_channel", "Local notifications  auto") in terminal.panels[0][1][1].values
    assert terminal.choices == [
        ("Editor mode", [("normal", "normal"), ("vim", "vim")], "normal"),
        ("Local notifications", [("auto", "auto"), ("terminal_bell", "terminal_bell"),
                                 ("iterm2", "iterm2"), ("kitty", "kitty"), ("ghostty", "ghostty"),
                                 ("notifications_disabled", "notifications_disabled")], "auto"),
    ]
    assert controller.settings.editor_mode == "vim"
    assert controller.settings.notification_channel == "kitty"
    assert terminal.editor_modes == ["vim"]
    assert _saved_settings(tmp_path) == {"editorMode": "vim", "preferredNotifChannel": "kitty"}
    assert ("editor_mode", "Editor mode  vim") in terminal.panels[2][1][1].values
    assert ("notification_channel", "Local notifications  kitty") in terminal.panels[2][1][1].values


@pytest.fixture
async def native_settings_controller(tmp_path, monkeypatch):
    from box_agent.agent_profiles import AgentProfile, apply_agent_profile, set_permission_mode
    from box_agent.agent_session import AgentSession
    from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
    from box_agent.llm import LLMClient, SessionBoundLLM
    from box_agent.session_context import HostBindings, SessionOptions
    from box_agent.session_control import SessionService
    from box_agent.session_log import SessionLog

    home, workspace = tmp_path / "state", tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    raw = LLMClient(api_key="fixture", model="working-model")
    config = Config(llm=LLMConfig(api_key="fixture", model="working-model"),
                    agent=AgentConfig(enable_memory=False, enable_memory_extraction=False),
                    tools=ToolsConfig(enable_mcp=False, enable_skills=False))
    log = SessionLog.create(home / "sessions", session_id="settings-activation", cwd=workspace)
    session = await AgentSession.open(
        config=config, options=SessionOptions(profile="cli", workspace_dir=workspace),
        host=HostBindings(llm_client=SessionBoundLLM(raw), tools=[],
                          system_prompt="Original Box system", session_log=log),
    )
    await set_permission_mode(session, "default")
    await apply_agent_profile(session, AgentProfile("original"))
    session._terminal_base_client = raw
    controller, _ = _controller(workspace)
    controller.session = session
    controller.session_id = "settings-activation"
    controller.sessions = SessionService(home / "sessions")
    controller.settings = CLISettings(agent="original", model="working-model")
    controller.remember(**controller.settings.to_dict())
    try:
        yield controller
    finally:
        await session.aclose()
        await raw.aclose()
        log.close()


@pytest.mark.asyncio
async def test_compact_mode_live_settings_transaction(native_settings_controller, monkeypatch, capsys):
    from box_agent.cli_settings import settings_path
    from box_agent.context_control import configure_context

    controller = native_settings_controller
    session = controller.session
    await controller.dispatch("/config set compact_mode codex")
    await controller.dispatch("/settings set auto_compact false")
    configure_context(session, compact_threshold=0.6, auto_compact=False)
    capsys.readouterr()
    await controller.dispatch("/settings get compact_mode")
    assert json.loads(capsys.readouterr().out) == "codex"
    assert session.context_policy["compact_mode"] == "codex"
    assert controller.sessions.metadata(controller.log)["compact_mode"] == "codex"
    path = settings_path(controller.workspace)
    before = path.read_bytes()
    policy = session.context_policy.copy()
    with pytest.raises(ValueError, match="compact_mode"):
        await controller.dispatch("/config set compact_mode invalid")

    def fail_metadata(log, values):
        raise OSError("cannot persist session")

    monkeypatch.setattr(controller.sessions, "record_metadata", fail_metadata)
    with pytest.raises(OSError, match="cannot persist session"):
        await controller.dispatch("/settings set compact_mode normal")
    assert path.read_bytes() == before
    assert controller.settings.compact_mode == "codex"
    assert session.context_policy == policy


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["/permissions default full", "/settings set permission_mode full"],
                         ids=["permissions", "settings"])
@pytest.mark.parametrize("later_writer", [None, "same", "different"], ids=["none", "same-bytes", "different-bytes"])
async def test_cancelled_committed_permission_keeps_file_metadata_and_controller(
    native_settings_controller, monkeypatch, command, later_writer,
):
    import threading
    from box_agent.cli_settings import SettingsActivation, save_settings
    from box_agent.session_control import SessionService

    controller = native_settings_controller
    session, log = controller.session, controller.log
    path = save_settings({"permission_mode": "default"}, workspace=controller.workspace)
    written, release = threading.Event(), threading.Event()
    record = SessionService.record_metadata
    commit = SettingsActivation.commit
    owner_thread = threading.get_ident()
    publication_threads = []

    def committed(activation):
        assert session.permission_mode == "full"
        assert controller.settings.permission_mode == "default"
        publication_threads.append(threading.get_ident())
        commit(activation)

    def hold_after_metadata(log, values):
        record(log, values)
        if values.get("permission_mode") == "full":
            written.set()
            assert release.wait(5)

    monkeypatch.setattr(SettingsActivation, "commit", committed)
    monkeypatch.setattr(SessionService, "record_metadata", staticmethod(hold_after_metadata))
    task = asyncio.create_task(controller.dispatch(command))
    try:
        assert await asyncio.to_thread(written.wait, 5)
        assert session.permission_mode == controller.settings.permission_mode == "default"
        assert controller.sessions.metadata(log)["permission_mode"] == "full"
        task.cancel()
        if later_writer is not None:
            await asyncio.to_thread(save_settings, {"permission_mode": "full" if later_writer == "same" else "default"},
                                    workspace=controller.workspace)
        before, identity = path.read_bytes(), path.stat()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
        assert task.cancelled()
        assert session.permission_mode == controller.settings.permission_mode == "full"
        assert session.config.tools.allow_full_access is True
        assert session.agent._input_allow_full_access is True
        assert controller.sessions.metadata(log)["permission_mode"] == "full"
        assert publication_threads == [owner_thread]
        assert path.read_bytes() == before
        after = path.stat()
        assert (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) == (
            identity.st_dev, identity.st_ino, identity.st_size, identity.st_mtime_ns,
        )
        assert json.loads(path.read_text())["permission_mode"] == (
            "default" if later_writer == "different" else "full"
        )
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_cancelled_permission_before_native_commit_restores_saved_default(
    native_settings_controller, monkeypatch,
):
    import threading
    import box_agent.cli_settings as settings

    controller = native_settings_controller
    path = settings.save_settings({"permission_mode": "default"}, workspace=controller.workspace)
    before_file, before_metadata = path.read_bytes(), controller.sessions.metadata(controller.log)
    saved = threading.Event()
    persist = settings._persist_settings

    def persisted(*args, **kwargs):
        written = persist(*args, **kwargs)
        saved.set()
        return written

    monkeypatch.setattr(settings, "_persist_settings", persisted)
    lock = controller.session._permission_switch_lock
    await lock.acquire()
    task = asyncio.create_task(controller.dispatch("/permissions default full"))
    try:
        assert await asyncio.to_thread(saved.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
    finally:
        lock.release()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert path.read_bytes() == before_file
    assert controller.sessions.metadata(controller.log) == before_metadata
    assert controller.session.permission_mode == controller.settings.permission_mode == "default"
    assert controller.session.config.tools.allow_full_access is False


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["/permissions default full", "/settings set permission_mode full"],
                         ids=["permissions", "settings"])
async def test_saved_permission_commit_publishes_consistent_native_state(native_settings_controller, command):
    from box_agent.cli_settings import settings_path

    controller = native_settings_controller
    await controller.dispatch(command)
    assert controller.settings.permission_mode == controller.session.permission_mode == "full"
    assert controller.session.config.tools.allow_full_access is True
    assert controller.sessions.metadata(controller.log)["permission_mode"] == "full"
    assert json.loads(settings_path(controller.workspace).read_text())["permission_mode"] == "full"


@pytest.mark.asyncio
@pytest.mark.parametrize("same_bytes", [False, True], ids=["different-bytes", "same-bytes"])
async def test_model_reset_rollback_preserves_later_file_and_metadata_owners(
    native_settings_controller, same_bytes,
):
    from box_agent.cli_commands import PendingTerminalState
    from box_agent.cli_settings import save_settings
    from box_agent.settings_store import SettingsConflictError

    controller = native_settings_controller
    save_settings({"model": "fallback-model"}, workspace=controller.workspace)
    path = save_settings({"model": "working-model"}, workspace=controller.workspace, scope="local")
    original_settings = controller.settings
    original_client = controller.session.agent.llm
    outcome = await controller.dispatch("/settings set model null --local")
    reopening = outcome.settings_reopen
    assert outcome.resume == controller.session_id and not reopening.settled
    assert controller.settings is original_settings and controller.session.agent.llm is original_client
    assert controller.sessions.metadata(controller.log)["model_reset_pending"] is True
    pending = PendingTerminalState(controller.session_id, controller.workspace.resolve(),
                                   ("/status",), ("pending.txt",), "unsent draft", "previous", ())
    reopening.pending_input = pending
    save_settings({"model": None} if same_bytes else {"theme": "dark"},
                  workspace=controller.workspace, scope="local")
    before, identity = path.read_bytes(), path.stat()
    controller.sessions.record_metadata(controller.log, {"model": "newer-model", "model_profile_revision": None})
    with pytest.raises(SettingsConflictError, match="newer metadata kept") as conflict:
        await reopening.arollback(ValueError("fixture reopening failed"), log=controller.log)
    assert len(conflict.value.settings_cleanup_errors) == 2
    assert all(isinstance(error, SettingsConflictError) for error in conflict.value.settings_cleanup_errors)
    metadata = controller.sessions.metadata(controller.log)
    assert metadata["model"] == "newer-model" and metadata.get("model_profile_revision") is None
    assert not metadata.get("model_reset_pending")
    assert path.read_bytes() == before
    after = path.stat()
    assert (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) == (
        identity.st_dev, identity.st_ino, identity.st_size, identity.st_mtime_ns,
    )
    assert reopening.pending_input is pending
    assert reopening.settled and not reopening.activation.committed

class _WiringTerminal:
    """接线用例的终端替身：记录选择与面板调用。"""

    def __init__(self, input_mode: str = "modern") -> None:
        self.input_mode = input_mode
        self.choices: list[tuple] = []
        self.panels: list[tuple] = []

    async def choose(self, title, values, current=None, **kwargs):
        self.choices.append((title, list(values), current))
        return None

    async def show_panel(self, title, tabs, *, initial: int = 0):
        self.panels.append((title, tabs, initial))
        return None

    def columns(self) -> int:
        return 80


# 每个管理命令与它打开的面板。
MANAGEMENT_PANELS = {
    "/mcp": "mcp",
    "/agents": "agents",
    "/permissions": "permissions",
    "/hooks": "hooks",
    "/memory": "memory",
}


def _wiring_controller(tmp_path, monkeypatch, *, panels: bool = True, input_mode: str = "modern"):
    """接线用例的控制器：五个面板函数换成记录调用的替身。"""

    import box_agent.cli_agents_panel as agents_module
    import box_agent.cli_commands as cli_commands
    import box_agent.cli_mcp_panel as mcp_module
    import box_agent.cli_memory_panel as memory_module
    import box_agent.cli_rules_panel as rules_module

    monkeypatch.setattr(cli_commands, "interactive_panels", lambda: panels)
    controller, _ = _controller(tmp_path)
    controller.terminal = _WiringTerminal(input_mode)
    controller.registry = SimpleNamespace(list=lambda: [], get=lambda name: None)
    controller.session.config.hooks = SimpleNamespace(hooks=[])
    controller.session.agent._hooks = []
    # /mcp 的参数解析读取会话工作目录。
    controller.session.agent.workspace_dir = tmp_path
    calls: list[str] = []

    async def record(name: str) -> CommandOutcome:
        calls.append(name)
        return CommandOutcome()

    monkeypatch.setattr(mcp_module, "mcp_panel", lambda controller: record("mcp"))
    monkeypatch.setattr(agents_module, "agents_panel", lambda controller: record("agents"))
    monkeypatch.setattr(rules_module, "permissions_panel", lambda controller: record("permissions"))
    monkeypatch.setattr(rules_module, "hooks_panel", lambda controller: record("hooks"))
    monkeypatch.setattr(memory_module, "memory_panel", lambda controller: record("memory"))
    return controller, calls


def _install_text_services(monkeypatch) -> None:
    """文本输出路径用到的服务替身。"""

    import box_agent.session_control as session_control
    import box_agent.terminal_mcp as terminal_mcp

    async def manage_mcp(config, action, *, name="", server_config=None, session=None, scope="user"):
        return {"success": True, "action": action, "name": name, "servers": []}

    async def manage_session_rules(session, namespace, action="list", *, entry_id=None,
                                   expected_fingerprint=None):
        return {"generation": 1, "entries": [], "diagnostics": []}

    monkeypatch.setattr(terminal_mcp, "manage_mcp", manage_mcp)
    monkeypatch.setattr(session_control, "manage_session_rules", manage_session_rules)


@pytest.mark.parametrize("command,panel", sorted(MANAGEMENT_PANELS.items()))
def test_management_commands_open_their_panel_without_arguments(tmp_path, monkeypatch, command, panel):
    controller, calls = _wiring_controller(tmp_path, monkeypatch)

    result = asyncio.run(controller.dispatch(command))

    assert calls == [panel]
    assert result == CommandOutcome()


@pytest.mark.parametrize("command,handled", [
    ("/mcp status", True),
    ("/agents list", True),
    ("/permissions rules list", True),
    ("/hooks list", True),
    ("/memory review", False),
])
def test_management_commands_with_arguments_keep_text_output(tmp_path, monkeypatch, capsys,
                                                             command, handled):
    controller, calls = _wiring_controller(tmp_path, monkeypatch)
    _install_text_services(monkeypatch)

    result = asyncio.run(controller.dispatch(command))

    assert calls == []
    assert result.handled is handled
    output = capsys.readouterr().out
    # /memory review 保持原样交给模型处理，不打印文本。
    assert bool(output) is handled


@pytest.mark.parametrize("command,panel", sorted(MANAGEMENT_PANELS.items()))
def test_management_commands_keep_text_output_without_interactive_panels(tmp_path, monkeypatch,
                                                                        command, panel, capsys):
    controller, calls = _wiring_controller(tmp_path, monkeypatch, panels=False)
    _install_text_services(monkeypatch)

    result = asyncio.run(controller.dispatch(command))

    assert calls == []
    output = capsys.readouterr().out
    if command == "/permissions":
        # 兼容输入下仍用文本选择器列出权限模式。
        assert controller.terminal.choices[0][0] == "Permissions"
    elif command == "/memory":
        # /memory 保持原有行为：交给模型处理，不打印文本。
        assert result.handled is False and not output
    else:
        assert output


@pytest.mark.parametrize("command,panel", sorted(MANAGEMENT_PANELS.items()))
def test_management_commands_keep_text_output_with_the_compatible_input_loop(tmp_path, monkeypatch,
                                                                             command, panel):
    controller, calls = _wiring_controller(tmp_path, monkeypatch, input_mode="legacy")
    _install_text_services(monkeypatch)

    asyncio.run(controller.dispatch(command))

    assert calls == []


def test_the_single_agent_command_keeps_its_picker(tmp_path, monkeypatch):
    controller, calls = _wiring_controller(tmp_path, monkeypatch)

    asyncio.run(controller.dispatch("/agent"))

    assert calls == []
    assert controller.terminal.choices[0][0] == "Main-session agent"


def _switch_controller(tmp_path, monkeypatch, *, panels: bool, input_mode: str = "modern"):
    """切换结果用例的控制器：现代输入宿主替身，模型服务由用例替换。"""

    import box_agent.cli_commands as cli_commands

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(cli_commands, "interactive_panels", lambda: panels)
    controller, writes = _controller(tmp_path)
    terminal = _PanelTerminal()
    terminal.input_mode = input_mode
    controller.terminal = terminal
    return controller, writes, terminal


def _install_switch_services(monkeypatch):
    """切换结果用例的模型服务替身：提交结果里的模型 ID 与请求值不同。"""

    import box_agent.terminal_models as models

    class FakePrepared:
        def __init__(self, model, profile_revision):
            self._receipt = {"model": model, "profile_revision": profile_revision, "effort": "default"}

        @property
        def receipt(self):
            return dict(self._receipt)

        def commit(self, *, before_bind=None):
            return dict(self._receipt)

        async def aclose(self):
            return None

    async def prepare(session, model=None, *, profile_revision=None, effort=None, effort_explicit=False):
        return FakePrepared(model, profile_revision)

    monkeypatch.setattr(models, "uses_model_catalog", lambda session: False)
    monkeypatch.setattr(models, "model_options", lambda config, session: [
        {"id": "gpt-5", "label": "gpt-5", "selected": True, "profile_revision": None},
        {"id": "gpt-4o", "label": "gpt-4o", "selected": False, "profile_revision": None},
    ])
    monkeypatch.setattr(models, "model_picker_efforts", AsyncMock(return_value={}))
    monkeypatch.setattr(models, "effort_options", lambda session: [
        {"id": name, "label": name, "source": "native_provider_parameters", "effective": {"reasoning_effort": name}}
        for name in ("high", "low")])
    monkeypatch.setattr(models, "prepare_model_selection", prepare)
    monkeypatch.setattr(models, "set_model", lambda session, model, profile_revision=None: {
        "model": "effective-model", "profile_revision": profile_revision, "effort": "default"})
    monkeypatch.setattr(models, "set_effort", lambda session, effort: {
        "effort": effort, "effective": "next_request", "source": "profile"})


def test_model_and_effort_switches_print_one_line_in_modern_terminal(tmp_path, monkeypatch, capsys):
    from box_agent.cli_input import ModelSelection

    controller, _, terminal = _switch_controller(tmp_path, monkeypatch, panels=True)
    _install_switch_services(monkeypatch)

    asyncio.run(controller.dispatch("/model gpt-4o"))
    assert capsys.readouterr().out.strip() == "Set model to effective-model"

    async def choose_model(title, values, *, current=None, effort_options=None, current_effort=None):
        return ModelSelection(value="1", effort=None, save_default=True)

    terminal.choose_model = choose_model
    asyncio.run(controller.dispatch("/model"))
    assert capsys.readouterr().out.strip() == "Set model to gpt-4o and saved as your default for new sessions"

    async def choose_model_session_only(title, values, *, current=None, effort_options=None, current_effort=None):
        return ModelSelection(value="1", effort=None, save_default=False)

    terminal.choose_model = choose_model_session_only
    asyncio.run(controller.dispatch("/model"))
    assert capsys.readouterr().out.strip() == "Set model to gpt-4o for this session only"

    asyncio.run(controller.dispatch("/effort high"))
    assert capsys.readouterr().out.strip() == "Set effort level to high"

    async def choose_effort(title, values, *, current=None):
        return ModelSelection(value="low", save_default=True)

    terminal.choose_effort = choose_effort
    asyncio.run(controller.dispatch("/effort"))
    assert capsys.readouterr().out.strip() == "Set effort level to low and saved as your default for new sessions"

    async def choose_effort_session_only(title, values, *, current=None):
        return ModelSelection(value="low", save_default=False)

    terminal.choose_effort = choose_effort_session_only
    asyncio.run(controller.dispatch("/effort"))
    assert capsys.readouterr().out.strip() == "Set effort level to low for this session only"


@pytest.mark.parametrize("panels, input_mode", [(False, "modern"), (True, "legacy")])
def test_model_and_effort_switches_keep_json_outside_modern_terminal(tmp_path, monkeypatch, capsys,
                                                                     panels, input_mode):
    controller, _, _ = _switch_controller(tmp_path, monkeypatch, panels=panels, input_mode=input_mode)
    _install_switch_services(monkeypatch)

    asyncio.run(controller.dispatch("/model gpt-4o"))
    assert json.loads(capsys.readouterr().out) == {
        "model": "effective-model", "profile_revision": None, "effort": "default"}

    asyncio.run(controller.dispatch("/effort high"))
    assert json.loads(capsys.readouterr().out) == {
        "effort": "high", "effective": "next_request", "source": "profile"}


def _install_compact_service(monkeypatch, result):
    import box_agent.context_control as context_control

    async def compact_session(session, *, instructions=""):
        return dict(result)

    monkeypatch.setattr(context_control, "compact_session", compact_session)


def test_compact_renders_the_summary_event_in_modern_terminal(tmp_path, monkeypatch, capsys):
    from box_agent.cli_renderer import TerminalRenderer

    controller, _, _ = _switch_controller(tmp_path, monkeypatch, panels=True)
    controller.session.agent.token_limit = 4096
    controller.renderer = TerminalRenderer(theme="plain", width=80)

    _install_compact_service(monkeypatch, {
        "before_tokens": 1200, "after_tokens": 300, "mode": "summary", "summary_calls": 1})
    asyncio.run(controller.dispatch("/compact"))
    output = capsys.readouterr().out
    assert "  ⎿  Compacted · 1,200 → 300 estimated tokens" in output
    assert "ctrl+o" not in output  # 没有摘要正文时不显示空的详情链接
    assert "{" not in output
    # 手动压缩不在回合内：渲染完指示器回到空闲
    assert controller.renderer.format_indicator() == ""

    _install_compact_service(monkeypatch, {
        "before_tokens": 800, "after_tokens": 200, "mode": "resource_shedding", "summary_calls": 0})
    asyncio.run(controller.dispatch("/compact"))
    output = capsys.readouterr().out
    assert "● Unloaded resource text" in output
    assert "800 → 200 tokens" in output
    assert "(no summary model call)" in output
    assert "{" not in output
    assert controller.renderer.format_indicator() == ""


@pytest.mark.parametrize("mode, after, notice", [
    ("fallback", 350, "No new summary"),
    ("unchanged", 1200, "Context unchanged"),
])
def test_manual_compaction_without_a_new_summary_does_not_link_an_old_one(
    tmp_path, monkeypatch, capsys, mode, after, notice,
):
    from box_agent.cli_renderer import TerminalRenderer
    from box_agent.cli_transcript import Transcript

    controller, _, _ = _switch_controller(tmp_path, monkeypatch, panels=True)
    controller.session.agent.token_limit = 4096
    transcript = Transcript()
    controller.renderer = TerminalRenderer(
        theme="plain", width=100, transcript=transcript, compaction_summary=lambda _: "Old summary",
    )
    _install_compact_service(monkeypatch, {
        "before_tokens": 1200, "after_tokens": after, "mode": mode, "summary_calls": 1,
    })
    asyncio.run(controller.dispatch("/compact"))
    output = capsys.readouterr().out
    assert notice in output and "Compacted" not in output and "ctrl+o" not in output
    assert transcript.entries[-1].summary is None
    if mode == "fallback":
        assert "originals remain in the session log" in output


def test_truncated_manual_summary_warns_and_sanitizes_the_preview(tmp_path, monkeypatch, capsys):
    from box_agent.cli_renderer import TerminalRenderer
    from box_agent.cli_transcript import Transcript

    controller, _, _ = _switch_controller(tmp_path, monkeypatch, panels=True)
    controller.session.agent.token_limit = 4096
    transcript = Transcript()
    controller.renderer = TerminalRenderer(
        theme="plain", width=100, transcript=transcript,
        compaction_summary=lambda _: "Last step\x1b[2J\napi_key=secret-example-token",
    )
    _install_compact_service(monkeypatch, {
        "before_tokens": 1200, "after_tokens": 300, "mode": "summary", "summary_calls": 2, "head_truncated": True,
    })
    asyncio.run(controller.dispatch("/compact"))
    output = capsys.readouterr().out
    assert "Summary excludes some earlier messages" in output and "Last step" in output
    for text in (output, transcript.entries[-1].summary):
        assert "\x1b" not in text and "secret-example-token" not in text


def test_compact_keeps_json_outside_modern_terminal(tmp_path, monkeypatch, capsys):
    controller, _, _ = _switch_controller(tmp_path, monkeypatch, panels=False)
    controller.session.agent.token_limit = 4096

    _install_compact_service(monkeypatch, {
        "before_tokens": 1200, "after_tokens": 300, "mode": "summary", "summary_calls": 1})
    asyncio.run(controller.dispatch("/compact"))

    assert json.loads(capsys.readouterr().out) == {
        "before_tokens": 1200, "after_tokens": 300, "mode": "summary", "summary_calls": 1}


@pytest.mark.asyncio
@pytest.mark.parametrize("tail", [
    "remove same --scope project extra", "remove same --scope projec",
    "remove same --scope", "remove same --scope user --scope project",
    "remove same extra", "remove", "get same extra", "list same", "status same",
    "enable same extra", "disable same extra", "reconnect same extra",
    'add new {"command":"fixture"} --scope project extra',
    'add new {"command":"fixture"} --scope user --scope project',
])
async def test_mcp_invalid_arguments_preserve_both_configurations(native_settings_controller, monkeypatch, tail):
    controller = native_settings_controller
    user = Path(os.environ["BOX_AGENT_HOME"]) / "user-mcp.json"
    project = controller.workspace / ".mcp.json"
    monkeypatch.setenv("BOX_AGENT_USER_MCP_CONFIG_PATH", str(user))
    original = json.dumps({"mcpServers": {"same": {"command": "fixture"}}, "extension": True}).encode()
    for path in (user, project):
        path.write_bytes(original)

    with pytest.raises(ValueError, match="Usage: /mcp"):
        await controller.dispatch("/mcp " + tail)

    assert user.read_bytes() == original
    assert project.read_bytes() == original


@pytest.mark.asyncio
async def test_mcp_valid_scope_mutates_only_selected_configuration(native_settings_controller, monkeypatch):
    controller = native_settings_controller
    user = Path(os.environ["BOX_AGENT_HOME"]) / "user-mcp.json"
    project = controller.workspace / ".mcp.json"
    monkeypatch.setenv("BOX_AGENT_USER_MCP_CONFIG_PATH", str(user))
    original = json.dumps({"mcpServers": {"same": {"command": "fixture"}}, "extension": True}).encode()
    for path in (user, project):
        path.write_bytes(original)

    await controller.dispatch("/mcp remove same --scope project")
    assert json.loads(project.read_text()) == {"mcpServers": {}, "extension": True}
    assert user.read_bytes() == original
    project.write_bytes(original)
    await controller.dispatch("/mcp remove same")
    assert json.loads(user.read_text()) == {"mcpServers": {}, "extension": True}
    assert project.read_bytes() == original


@pytest.mark.asyncio
async def test_mcp_add_preserves_json_and_explicit_file(native_settings_controller, monkeypatch):
    controller = native_settings_controller
    user = Path(os.environ["BOX_AGENT_HOME"]) / "user-mcp.json"
    monkeypatch.setenv("BOX_AGENT_USER_MCP_CONFIG_PATH", str(user))
    config = {"command": "fixture", "args": ["--scope project", "O'Brien", r"C:\fixture"]}
    await controller.dispatch("/mcp add literal " + json.dumps(config) + " --scope project")
    project = controller.workspace / ".mcp.json"
    assert json.loads(project.read_text())["mcpServers"]["literal"] == config
    config_file = controller.workspace / "server config.json"
    config_file.write_text(json.dumps(config), encoding="utf-8")
    await controller.dispatch('/mcp add from-file @"server config.json" --scope user')
    assert json.loads(user.read_text())["mcpServers"]["from-file"] == config


@pytest.mark.parametrize("tail,action,name,scope", [
    ("", "status", "", "user"), ("--scope project", "status", "", "project"),
    ("status --scope user", "status", "", "user"), ("list --scope project", "list", "", "project"),
    ("get fixture --scope project", "get", "fixture", "project"),
    ("enable fixture --scope project", "enable", "fixture", "project"),
    ("disable fixture", "disable", "fixture", "user"),
    ("reconnect fixture", "reconnect", "fixture", "user"),
])
def test_mcp_interactive_actions_parse_complete_arguments(tmp_path, tail, action, name, scope):
    from box_agent.cli_commands import parse_interactive_mcp_arguments

    assert parse_interactive_mcp_arguments(tail, workspace=tmp_path) == {
        "action": action, "name": name, "scope": scope, "server_config": None,
    }
