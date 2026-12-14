import asyncio
from dataclasses import replace
import json
from pathlib import Path
import shlex
import subprocess
import sys
from time import monotonic
from types import SimpleNamespace

import pytest

from box_agent.command_hooks import CommandHookError, CommandHookRuntime, parse_command_hook_entries
from box_agent.command_hook_process import CommandProcessResult, run_command_hook
from box_agent.composition import standalone_tool_hooks
from box_agent.kernel.hook_types import ResultText
from box_agent.project_approvals import ProjectApprovalStore
from box_agent.settings_store import SettingsConflictError, SettingsLayer


def command_script(tmp_path, body, name="hook"):
    script = tmp_path / f"{name}.py"
    script.write_text(body, encoding="utf-8")
    arguments = [sys.executable, str(script)]
    return subprocess.list2cmdline(arguments) if sys.platform == "win32" else shlex.join(arguments)


def save_hooks(home, workspace, hooks, scope="user"):
    if scope == "legacy_user":
        path = home / "config" / "cli-settings.json"
    else:
        path = home / "settings.json" if scope == "user" else workspace / ".box-agent" / (
            "settings.local.json" if scope == "local" else "settings.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"hooks": hooks}, ensure_ascii=False), encoding="utf-8")
    return path


def definition(event, command, *, timeout=5, matcher="*"):
    return {event: [{"matcher": matcher, "hooks": [{"type": "command", "command": command, "timeout": timeout}]}]}


async def runtime_at(tmp_path, hooks, scope="user"):
    home, workspace = tmp_path / "home", tmp_path / "workspace"
    home.mkdir(exist_ok=True)
    workspace.mkdir(exist_ok=True)
    save_hooks(home, workspace, hooks, scope)
    approvals = await ProjectApprovalStore.open(workspace, home=home)
    return await CommandHookRuntime.load(workspace, "fixture-session", home=home, approvals=approvals)


def record_command_hooks(monkeypatch):
    calls = []

    async def run(command, document, **kwargs):
        calls.append((command, document))
        return CommandProcessResult(0)

    monkeypatch.setattr("box_agent.command_hooks.run_command_hook", run)
    return calls


async def test_user_hook_fallback_and_empty_override_keep_session_snapshot(tmp_path, monkeypatch):
    calls = record_command_hooks(monkeypatch)
    runtime = await runtime_at(tmp_path, definition("Notification", "legacy-hook"), "legacy_user")
    try:
        (runtime.home / "settings.json").write_text('{"theme": "dark"}\n', encoding="utf-8")
        await runtime.manage("reload", is_idle=lambda: True)
        assert [entry.scope for entry in runtime.snapshot.entries] == ["legacy_user"]
        await runtime.require("Notification", {})
        snapshot = runtime.snapshot

        save_hooks(runtime.home, runtime.workspace, {})
        await runtime.require("Notification", {})
        assert runtime.snapshot is snapshot
        assert [command for command, _ in calls] == ["legacy-hook", "legacy-hook"]

        await runtime.manage("reload", is_idle=lambda: True)
        assert runtime.list()["entries"] == []
        assert (await runtime.require("Notification", {})).results == ()
        assert [command for command, _ in calls] == ["legacy-hook", "legacy-hook"]

        save_hooks(runtime.home, runtime.workspace, [], "legacy_user")
        await runtime.manage("reload", is_idle=lambda: True)
        assert runtime.list()["entries"] == []
    finally:
        await runtime.close()


@pytest.mark.parametrize("scope", ["legacy_user", "user"])
@pytest.mark.parametrize("hooks", [None, []], ids=["null", "array"])
async def test_invalid_active_user_hook_namespace_is_rejected(tmp_path, scope, hooks):
    home, workspace = tmp_path / "home", tmp_path / "workspace"
    save_hooks(home, workspace, definition("SessionStart", "legacy-hook"), "legacy_user")
    if scope == "legacy_user":
        (home / "settings.json").write_text('{"theme": "dark"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid command Hook event mapping"):
        await runtime_at(tmp_path, hooks, scope)


async def test_user_project_and_local_hooks_keep_explicit_order_and_duplicates(tmp_path, monkeypatch):
    calls = record_command_hooks(monkeypatch)
    home, workspace = tmp_path / "home", tmp_path / "workspace"
    legacy = {**definition("Notification", "legacy-notification"),
              **definition("SessionStart", "legacy-start")}
    save_hooks(home, workspace, legacy, "legacy_user")
    user = definition("Notification", "same-hook")
    user["Notification"][0]["hooks"].append({"type": "command", "command": "user-middle"})
    user["Notification"].append({"hooks": [{"type": "command", "command": "same-hook"}]})
    for scope, tail in (("project", "project-tail"), ("local", "local-tail")):
        hooks = definition("Notification", "same-hook")
        hooks["Notification"][0]["hooks"].append({"type": "command", "command": tail})
        save_hooks(home, workspace, hooks, scope)
    runtime = await runtime_at(tmp_path, user)
    try:
        assert [entry.scope for entry in runtime.snapshot.entries] == [
            "user", "user", "user", "project", "project", "local", "local",
        ]
        for entry in runtime.snapshot.entries:
            if entry.scope in {"project", "local"}:
                await runtime.manage("approve", entry_id=entry.id,
                    expected_fingerprint=entry.fingerprint, is_idle=lambda: True)
        assert (await runtime.require("SessionStart", {})).results == ()
        assert calls == []
        outcome = await runtime.require("Notification", {})
        assert len(outcome.results) == 7
        assert [command for command, _ in calls] == [
            "same-hook", "user-middle", "same-hook", "same-hook", "project-tail",
            "same-hook", "local-tail",
        ]
    finally:
        await runtime.close()


async def test_json_stdin_is_utf8_literal_and_both_streams_are_drained_and_bounded(tmp_path):
    capture = tmp_path / "stdin.json"
    command = command_script(tmp_path, "import pathlib, sys\n"
        f"pathlib.Path({str(capture)!r}).write_bytes(sys.stdin.buffer.read())\n"
        "sys.stdout.buffer.write(b'a' * 150000)\nsys.stderr.buffer.write(b'b' * 150000)\n")
    runtime = await runtime_at(tmp_path, definition("UserPromptSubmit", command))
    text = '中文 😀\n$(not-a-command) `literal` "quoted"'
    outcome = await runtime.require("UserPromptSubmit", {"text": text}, run_id="input-1")
    received = json.loads(capture.read_text(encoding="utf-8"))
    assert received == {"event": "UserPromptSubmit", "workspace": str(runtime.workspace),
                        "sessionId": "fixture-session", "runId": "input-1", "payload": {"text": text}}
    result, = outcome.results
    assert result.returncode == 0
    assert result.stdout == "a" * 32768 and result.stderr == "b" * 32768
    assert result.stdout_truncated and result.stderr_truncated
    assert runtime.list()["diagnostics"][0]["stdoutTruncated"]
    await runtime.close()


@pytest.mark.parametrize("event", ["PreToolUse", "UserPromptSubmit", "SessionStart", "PreCompact", "Stop", "SubagentStop"])
@pytest.mark.parametrize("exit_code,expected", [(2, "HOOK_DENIED"), (3, "HOOK_EXECUTION_FAILED")])
async def test_front_event_exit_codes_block_explicitly(tmp_path, event, exit_code, expected):
    command = command_script(tmp_path, f"import sys\nsys.stderr.buffer.write('检查失败'.encode('utf-8'))\nsys.exit({exit_code})\n")
    runtime = await runtime_at(tmp_path, definition(event, command))
    with pytest.raises(CommandHookError) as caught:
        await runtime.require(event, {})
    assert caught.value.code == expected and caught.value.outcome.reason == "检查失败"
    await runtime.close()


@pytest.mark.parametrize("event", ["PostToolUse", "SessionEnd", "Notification"])
async def test_post_event_failure_is_reported_without_stopping_later_commands(tmp_path, event):
    marker = tmp_path / "later"
    fail = command_script(tmp_path, "raise SystemExit(3)\n", "failed")
    success = command_script(tmp_path, f"from pathlib import Path\nPath({str(marker)!r}).write_text('ran')\n", "later")
    hooks = definition(event, fail)
    hooks[event][0]["hooks"].append({"type": "command", "command": success})
    runtime = await runtime_at(tmp_path, hooks)
    outcome = await runtime.dispatch(event, {})
    assert not outcome.allowed and outcome.code == "HOOK_EXECUTION_FAILED"
    assert len(outcome.results) == 2 and marker.read_text() == "ran"
    await runtime.close()


async def test_project_requires_exact_approval_and_keeps_running_snapshot_until_reload(tmp_path):
    marker = tmp_path / "approved"
    command = command_script(tmp_path, f"from pathlib import Path\nPath({str(marker)!r}).write_text('ran')\n")
    hooks = definition("Notification", command)
    runtime = await runtime_at(tmp_path, hooks, "project")
    entry, = runtime.list()["entries"]
    assert not entry["approved"] and not entry["active"]
    assert (await runtime.dispatch("Notification", {})).results == ()
    assert not marker.exists()
    with pytest.raises(RuntimeError, match="active turn"):
        await runtime.manage("approve", entry_id=entry["id"], expected_fingerprint=entry["fingerprint"], is_idle=lambda: False)
    await runtime.manage("approve", entry_id=entry["id"], expected_fingerprint=entry["fingerprint"], is_idle=lambda: True)
    assert runtime.list()["entries"][0]["approved"]
    await runtime.require("Notification", {})
    assert marker.exists()
    marker.unlink()
    hooks["Notification"][0]["hooks"][0]["command"] += " invalid-argument"
    save_hooks(runtime.home, runtime.workspace, hooks, "project")
    reopened = runtime.rebind("same-session")
    await reopened.require("Notification", {})
    assert marker.exists()
    marker.unlink()
    with pytest.raises(SettingsConflictError, match="changed"):
        await runtime.manage("approve", entry_id=entry["id"], expected_fingerprint=entry["fingerprint"], is_idle=lambda: True)
    await runtime.manage("reload", is_idle=lambda: True)
    assert not runtime.list()["entries"][0]["approved"]
    assert (await runtime.dispatch("Notification", {})).results == ()
    await reopened.close()
    await runtime.close()


async def test_approval_does_not_publish_unrelated_new_hooks_and_revoke_disables_target(tmp_path):
    command = command_script(tmp_path, "pass\n")
    runtime = await runtime_at(tmp_path, definition("Notification", command), "project")
    entry, = runtime.list()["entries"]
    hooks = {**definition("Notification", command), **definition("SessionStart", command)}
    save_hooks(runtime.home, runtime.workspace, hooks, "project")
    await runtime.manage("approve", entry_id=entry["id"], expected_fingerprint=entry["fingerprint"], is_idle=lambda: True)
    assert len(runtime.list()["entries"]) == 1
    await runtime.manage("revoke", entry_id=entry["id"], expected_fingerprint=entry["fingerprint"], is_idle=lambda: True)
    assert not runtime.list()["entries"][0]["active"]
    await runtime.close()


@pytest.mark.parametrize("failure", ["write", "configuration_race", "busy", "cancel"])
async def test_approval_failure_keeps_snapshot_and_rolls_back_persistent_grant(tmp_path, monkeypatch, failure):
    command = command_script(tmp_path, "pass\n")
    hooks = definition("SessionStart", command)
    runtime = await runtime_at(tmp_path, hooks, "project")
    original = runtime.snapshot
    entry, = original.entries
    idle = True
    write = runtime.approvals.set_approved

    async def interrupted(target, approved):
        nonlocal idle
        if failure == "write":
            raise OSError("fixture store unavailable")
        change = await write(target, approved)
        if failure == "configuration_race":
            changed = definition("SessionStart", command + " changed")
            save_hooks(runtime.home, runtime.workspace, changed, "project")
        elif failure == "busy":
            idle = False
        elif failure == "cancel":
            asyncio.current_task().cancel()
        return change

    monkeypatch.setattr(runtime.approvals, "set_approved", interrupted)
    error = {"write": OSError, "configuration_race": SettingsConflictError, "busy": RuntimeError,
             "cancel": asyncio.CancelledError}[failure]
    with pytest.raises(error):
        await runtime.manage("approve", entry_id=entry.id, expected_fingerprint=entry.fingerprint,
                             is_idle=lambda: idle)
    assert runtime.snapshot is original and not runtime.approvals.is_approved(entry.target)
    reopened = await ProjectApprovalStore.open(runtime.workspace, home=runtime.home)
    assert not reopened.is_approved(entry.target)
    await runtime.close()


async def test_process_start_failure_is_an_explicit_hook_error(tmp_path):
    result = await run_command_hook("unreachable", {}, workspace=tmp_path / "missing", timeout=5,
                                    deadline=monotonic() + 10, is_cancelled=lambda: False)
    assert result.returncode is None and result.error.startswith("Could not execute command Hook:")


async def test_real_shell_preserves_spaces_unicode_and_quoted_arguments(tmp_path):
    scripts = tmp_path / "hook scripts 中文"
    scripts.mkdir()
    command = command_script(scripts,
        "import json,sys\n"
        "payload=json.loads(sys.stdin.buffer.read().decode('utf-8'))\n"
        "sys.stdout.buffer.write(json.dumps({'argument':sys.argv[1], 'payload':payload}, ensure_ascii=False).encode('utf-8'))\n",
        "capture hook")
    argument = 'literal space 中文 & value'
    command += " " + (subprocess.list2cmdline([argument]) if sys.platform == "win32" else shlex.quote(argument))
    result = await run_command_hook(command, {"text": "原文 😀"}, workspace=tmp_path, timeout=5,
                                    deadline=monotonic() + 10, is_cancelled=lambda: False)
    assert result.returncode == 0 and result.error is None, result.stderr
    assert json.loads(result.stdout) == {"argument": argument, "payload": {"text": "原文 😀"}}


async def test_owned_windows_factory_keeps_suspended_assignment_before_resume(monkeypatch):
    from box_agent.tools import bash_windows_job

    operations = []

    class Job:
        def assign(self, pid):
            operations.append(("assign", pid))

        def resume(self, pid):
            operations.append(("resume", pid))

    process = SimpleNamespace(pid=72, returncode=None)

    async def shell(command, **kwargs):
        assert command == '"quoted program" "quoted argument"'
        assert kwargs["creationflags"] & 0x00000004
        operations.append(("spawn", 72))
        return process

    monkeypatch.setattr(bash_windows_job, "WindowsCommandJob", Job)
    result = await bash_windows_job.create_owned_windows_subprocess(
        '"quoted program" "quoted argument"', _spawn=shell,
    )
    assert result is process and isinstance(result._box_agent_windows_job, Job)
    assert operations == [("spawn", 72), ("assign", 72), ("resume", 72)]


async def test_mcp_matcher_uses_original_server_and_remote_identity(tmp_path):
    command = command_script(tmp_path, "raise SystemExit(2)\n")
    runtime = await runtime_at(tmp_path, definition("PreToolUse", command, matcher="mcp__files__write"))
    tools = {"mcp_visible_alias": SimpleNamespace(name="mcp_visible_alias", server_name="files", remote_name="write")}
    async with standalone_tool_hooks({"llm": None, "tools": {}, "hooks": [runtime.provider(tool_resolver=tools.get)]}) as bus:
        result = await bus.before_tool(replace(bus.context, event="tool.before_execution",
            payload={"tool_name": "mcp_visible_alias"}), {})
        assert result.action == "deny" and result.code == "HOOK_DENIED"
    await runtime.close()


@pytest.mark.parametrize("hooks", [
    [], {"Unknown": []}, {"Stop": {}}, {"Stop": [{"hooks": [], "unknown": True}]},
    {"Stop": [{"matcher": "Bash", "hooks": []}]}, {"Stop": [{"hooks": [{"type": "python", "command": "x"}]}]},
    {"Stop": [{"hooks": [{"type": "command", "command": ""}]}]},
    *[definition("Stop", "echo ok", timeout=value) for value in [0, -1, 6, True, "5"]],
])
async def test_invalid_configuration_never_becomes_a_silent_noop(tmp_path, hooks):
    with pytest.raises(ValueError):
        await runtime_at(tmp_path, hooks)


async def test_provider_uses_final_tool_arguments_and_retains_post_failure_result(tmp_path):
    command = command_script(tmp_path, "raise SystemExit(2)\n")
    runtime = await runtime_at(tmp_path, {**definition("PreToolUse", command, matcher="Bash(git:*)"),
                                        **definition("PostToolUse", command)})
    provider = runtime.provider(tool_resolver=lambda name: SimpleNamespace(name=name))
    async with standalone_tool_hooks({"llm": None, "tools": {}, "hooks": [provider]}) as bus:
        base = replace(bus.context, event="tool.before_execution", payload={"tool_name": "bash"})
        assert (await bus.before_tool(base, {"command": "echo ok"})).action == "allow"
        blocked = await bus.before_tool(base, {"command": "echo ok && git status"})
        assert blocked.action == "deny" and blocked.code == "HOOK_DENIED"
        post = await bus.after_tool(replace(base, event="tool.after_execution", payload={
            "tool_name": "bash", "success": True, "executed": True,
        }), ResultText("actual tool output"))
        assert post.text.content == "actual tool output" and not post.suppressed
    await runtime.close()


@pytest.mark.parametrize("event", ["PreToolUse", "PostToolUse", "Stop", "PreCompact"])
async def test_command_provider_is_not_capped_by_one_second_observer_budget(tmp_path, event):
    command = command_script(tmp_path, "import time\ntime.sleep(1.1)\n")
    runtime = await runtime_at(tmp_path, definition(event, command))
    async with standalone_tool_hooks({"llm": None, "tools": {}, "hooks": [runtime.provider()]}) as bus:
        base = replace(bus.context, payload={"tool_name": "read_file", "executed": True, "success": True})
        if event == "PreToolUse":
            result = await bus.before_tool(replace(base, event="tool.before_execution"), {})
            assert result.action == "allow"
        elif event == "PostToolUse":
            result = await bus.after_tool(replace(base, event="tool.after_execution"), ResultText("visible"))
            assert result.text.content == "visible" and not runtime.list()["diagnostics"]
        elif event == "Stop":
            assert (await bus.before_finish(replace(base, event="run.before_finish"))).action == "allow"
        else:
            assert (await bus.before_compact(replace(base, event="context.before_compact"))).allowed
    await runtime.close()


async def test_chain_ten_second_budget_prevents_later_command_start(tmp_path):
    marker = tmp_path / "late-command"
    slow = command_script(tmp_path, "import time\ntime.sleep(4)\n", "slow")
    late = command_script(tmp_path, f"from pathlib import Path\nPath({str(marker)!r}).write_text('wrong')\n", "late")
    hooks = {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": c}
                                            for c in (slow, slow, slow, late)]}]}
    runtime = await runtime_at(tmp_path, hooks)
    started = monotonic()
    outcome = await runtime.dispatch("UserPromptSubmit", {})
    assert not outcome.allowed and outcome.code == "HOOK_EXECUTION_FAILED"
    assert len(outcome.results) == 3 and not marker.exists()
    assert 9.5 <= monotonic() - started < 16
    await runtime.close()


@pytest.mark.parametrize("cancel", [False, True])
async def test_timeout_and_cancellation_stop_owned_descendants_before_return(tmp_path, cancel):
    marker, ready, release = tmp_path / "escaped-child", tmp_path / "ready", tmp_path / "release"
    child_code = ("import time,pathlib\n"
        f"while not pathlib.Path({str(release)!r}).exists(): time.sleep(0.01)\n"
        f"pathlib.Path({str(marker)!r}).write_text('escaped')\n")
    command = command_script(tmp_path, "import subprocess,sys,time,pathlib\n"
        f"subprocess.Popen([sys.executable, '-c', {child_code!r}])\n"
        f"pathlib.Path({str(ready)!r}).write_text('ready')\ntime.sleep(30)\n")
    task = asyncio.create_task(run_command_hook(command, {}, workspace=tmp_path,
        timeout=5 if cancel else 3, deadline=monotonic() + 10, is_cancelled=lambda: False))
    deadline = monotonic() + 4
    while not ready.exists() and not task.done() and monotonic() < deadline:
        await asyncio.sleep(0.01)
    assert ready.exists()
    if cancel:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        assert (await task).error == "Command Hook timed out"
    release.touch()
    await asyncio.sleep(0.9)
    assert not marker.exists()


async def test_runtime_close_awaits_its_owned_execution(tmp_path):
    ready = tmp_path / "ready"
    command = command_script(tmp_path, f"import pathlib,time\npathlib.Path({str(ready)!r}).touch()\ntime.sleep(30)\n")
    runtime = await runtime_at(tmp_path, definition("Notification", command))
    dispatch = asyncio.create_task(runtime.dispatch("Notification", {}))
    while not ready.exists() and not dispatch.done():
        await asyncio.sleep(0.01)
    await runtime.close()
    with pytest.raises(asyncio.CancelledError):
        await dispatch
    assert not runtime._tasks


@pytest.mark.parametrize("selection", ["fallback", "empty", "current"])
def test_pure_hook_parser_uses_only_selected_namespace(tmp_path, monkeypatch, selection):
    import box_agent.command_hooks as command_hooks

    def unexpected(*args, **kwargs):
        pytest.fail("The pure parser must not read settings or approval storage")

    monkeypatch.setattr(command_hooks, "read_settings_layers", unexpected)
    monkeypatch.setattr(ProjectApprovalStore, "is_approved", unexpected)
    legacy = definition("Notification", "legacy command") if selection == "fallback" else []
    user = ({"theme": "dark"} if selection == "fallback" else
            {"hooks": {} if selection == "empty" else definition("Notification", "current command")})
    layers = [
        SettingsLayer("legacy_user", tmp_path / "legacy.json", {"hooks": legacy}),
        SettingsLayer("user", tmp_path / "user.json", user),
        SettingsLayer("project", tmp_path / "project.json", {"hooks": definition("Stop", "project command")}),
        SettingsLayer("local", tmp_path / "local.json", {"hooks": definition("Stop", "local command")}),
    ]
    before = json.dumps([layer.values for layer in layers], sort_keys=True)
    entries = parse_command_hook_entries(iter(layers))
    expected_user = {"fallback": ["legacy command"], "empty": [], "current": ["current command"]}[selection]
    assert [entry.command for entry in entries] == [*expected_user, "project command", "local command"]
    assert [entry.approved for entry in entries] == [True] * len(expected_user) + [False, False]
    assert [entry.scope for entry in entries[-2:]] == ["project", "local"]
    assert json.dumps([layer.values for layer in layers], sort_keys=True) == before
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("entry_id,fingerprint", [
    (None, "0" * 64), ("", "0" * 64), (17, "0" * 64),
    ("entry", None), ("entry", "0" * 63), ("entry", "G" * 64),
])
async def test_hook_approval_invalid_parameter_shapes_remain_value_errors(tmp_path, entry_id, fingerprint):
    runtime = await runtime_at(tmp_path, definition("SessionStart", "echo approved"), "project")
    original = runtime.snapshot
    try:
        with pytest.raises(ValueError, match="entry ID and valid fingerprint"):
            await runtime.manage("approve", entry_id=entry_id, expected_fingerprint=fingerprint, is_idle=lambda: True)
        assert runtime.snapshot is original and not runtime.approvals.path.exists()
    finally:
        await runtime.close()


@pytest.mark.parametrize("same_bytes", [False, True], ids=["different-bytes", "same-bytes"])
async def test_cancelled_hook_management_retains_diagnostics_and_newer_writer(tmp_path, monkeypatch, same_bytes):
    import box_agent.command_hooks as command_hooks
    from box_agent.project_approvals import ApprovalChange
    from box_agent.settings_store import _write_bytes

    runtime = await runtime_at(tmp_path, definition("SessionStart", "echo approved"), "project")
    original = runtime.snapshot
    entry, = original.entries
    run_io = command_hooks.run_session_io
    rollback = ApprovalChange.rollback
    entered, blocked = asyncio.Event(), asyncio.Event()
    calls = 0
    cancellations = []
    old_cause = ValueError("original cancellation cause")
    old_context = OSError("original cancellation context")
    cleanup_cause = ValueError("rollback cause")
    cleanup_context = OSError("rollback context")

    async def hold_recheck(function, *args, **kwargs):
        nonlocal calls
        if function is command_hooks._entries:
            calls += 1
            if calls == 2:
                entered.set()
                try:
                    await blocked.wait()
                except asyncio.CancelledError as error:
                    cancellations.append(error)
                    error.__cause__, error.__context__ = old_cause, old_context
                    raise
        return await run_io(function, *args, **kwargs)

    async def record_rollback(change):
        try:
            await rollback(change)
        except SettingsConflictError as error:
            error.__cause__, error.__context__ = cleanup_cause, cleanup_context
            raise

    monkeypatch.setattr(command_hooks, "run_session_io", hold_recheck)
    monkeypatch.setattr(ApprovalChange, "rollback", record_rollback)
    task = asyncio.create_task(runtime.manage(
        "approve", entry_id=entry.id, expected_fingerprint=entry.fingerprint, is_idle=lambda: True,
    ))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        path = runtime.approvals.path
        external = path.read_bytes() if same_bytes else b'{"version": 1, "entries": []}\n'
        await asyncio.to_thread(_write_bytes, path, external)
        replacement_inode = path.stat().st_ino
        task.cancel()
        with pytest.raises(asyncio.CancelledError) as failed:
            await task
        assert task.cancelled() and len(cancellations) == 1
        pending, reachable = [failed.value], {}
        while pending:
            error = pending.pop()
            if id(error) in reachable:
                continue
            reachable[id(error)] = error
            pending.extend(link for link in (error.__cause__, error.__context__) if link is not None)
        assert id(cancellations[0]) in reachable
        assert all(id(error) in reachable for error in (old_cause, old_context, cleanup_cause, cleanup_context))
        assert any(isinstance(error, SettingsConflictError) and "newer contents kept" in str(error)
                   for error in reachable.values())
        assert runtime.snapshot is original
        assert path.read_bytes() == external and path.stat().st_ino == replacement_inode
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await runtime.close()
