"""ACP lifecycle regressions through the real session and prompt adapters."""

import asyncio
import json
from pathlib import Path

import pytest

from box_agent.acp import BoxACPAgent
from box_agent.command_hooks import CommandHookError
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.session_log import SessionLog
from tests.test_acp import DummyConn
from tests.test_command_hooks import command_script, definition
from tests.test_project_services import TextModel
from tests.test_run_api import stop_command_barrier, wait_for_command_barrier


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def _server(tmp_path, monkeypatch, *, model=None):
    home, work = tmp_path / "home", tmp_path / "workspace"
    home.mkdir(exist_ok=True)
    work.mkdir(exist_ok=True)
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    config = Config(
        llm=LLMConfig(api_key="synthetic-lifecycle-fixture"),
        agent=AgentConfig(enable_memory=False, enable_memory_extraction=False),
        tools=ToolsConfig(enable_mcp=False, enable_skills=False, enable_sub_agent=False),
    )
    return BoxACPAgent(DummyConn(), config, model or TextModel(), [], "Lifecycle fixture."), home, work


@pytest.mark.parametrize("interruption", ["failure", "cancel"])
@pytest.mark.parametrize("close_before_retry", [False, True])
async def test_acp_failed_reopen_retains_snapshot_until_retry_or_explicit_close(
    tmp_path, monkeypatch, interruption, close_before_retry,
):
    server, home, work = _server(tmp_path, monkeypatch)
    control, ready, release = tmp_path / "reopen-mode", tmp_path / "reopen-ready", tmp_path / "reopen-release"
    command = command_script(tmp_path,
        "import json,sys,time\nfrom pathlib import Path\n"
        "event=json.load(sys.stdin)\n"
        f"control=Path({str(control)!r})\n"
        "if event['payload']['reason']=='reconfigure' and control.exists():\n"
        "    mode=control.read_text(encoding='utf-8')\n"
        "    control.unlink()\n"
        f"    Path({str(ready)!r}).touch()\n"
        "    if mode=='failure':\n"
        "        sys.stderr.write('reopen fixture rejected')\n"
        "        raise SystemExit(2)\n"
        f"    while not Path({str(release)!r}).exists():\n"
        "        time.sleep(0.01)\n",
        "reopen lifecycle")
    project_command = command_script(tmp_path, "pass\n", "approved project notification")
    _write_json(home / "settings.json", {"hooks": definition("SessionStart", command)})
    project_file = work / ".box-agent/settings.json"
    _write_json(project_file, {
        "permissions": {"allow": ["Read"]}, "hooks": definition("Notification", project_command),
    })
    nested = work / "nested"
    nested.mkdir()
    source = nested / "data.txt"
    source.write_text("nested input", encoding="utf-8")
    (nested / "AGENTS.md").write_text("REOPEN_ACTIVE_DIRECTORY_RULE.", encoding="utf-8")
    attempt = None
    try:
        opened = await server.new_session(str(work), [], session_id="snapshot-session")
        handle = opened.session_id
        state = server._sessions[handle]
        rules = await server.ext_method("permissions/rules", {"sessionId": handle})
        entry, = rules["entries"]
        await server.ext_method("permissions/rules", {
            "sessionId": handle, "action": "approve", "entryId": entry["id"],
            "expectedFingerprint": entry["fingerprint"],
        })
        hooks = await server.ext_method("hooks/commands", {"sessionId": handle})
        hook, = [entry for entry in hooks["entries"] if entry["scope"] == "project"]
        await server.ext_method("hooks/commands", {
            "sessionId": handle, "action": "approve", "entryId": hook["id"],
            "expectedFingerprint": hook["fingerprint"],
        })
        await state.project_instructions.activate_authorized_path(source)
        permissions_snapshot = state.permission_rules.snapshot
        hooks_snapshot = state.command_hooks.snapshot
        active = state.project_instructions.snapshot.active_directories
        assert nested.resolve() in active
        assert any(entry.approved and entry.scope == "project" for entry in hooks_snapshot.entries)

        replacement = command_script(tmp_path, "pass\n", "new lifecycle")
        _write_json(home / "settings.json", {
            "permissions": {"allow": ["Bash"]}, "hooks": definition("SessionStart", replacement),
        })
        _write_json(project_file, {
            "permissions": {"allow": ["Write"]}, "hooks": definition("Notification", replacement),
        })
        control.write_text(interruption, encoding="utf-8")
        attempt = asyncio.create_task(server.new_session(str(work), [], session_id="snapshot-session"))
        if interruption == "failure":
            with pytest.raises(CommandHookError, match="HOOK_DENIED"):
                await asyncio.wait_for(attempt, 5)
            assert ready.exists()
        else:
            await wait_for_command_barrier(ready, attempt)
            attempt.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(attempt, 5)
        assert handle not in server._sessions
        cached = server._project_service_snapshots[handle]
        assert cached["workspace"] == str(work.resolve())
        assert cached["permissions"].snapshot is permissions_snapshot
        assert cached["hooks"].snapshot is hooks_snapshot
        assert cached["instructions"].snapshot.active_directories == active

        if close_before_retry:
            await server.close_session(handle)
            assert handle not in server._project_service_snapshots
        restored = await server.new_session(str(work), [], session_id="snapshot-session")
        restored_state = server._sessions[restored.session_id]
        assert restored.session_id == handle
        assert handle not in server._project_service_snapshots
        if close_before_retry:
            assert restored_state.permission_rules.snapshot is not permissions_snapshot
            assert "Bash" in {entry["rule"] for entry in restored_state.permission_rules.list()["entries"]}
            assert nested.resolve() not in restored_state.project_instructions.snapshot.active_directories
        else:
            assert restored_state.permission_rules.snapshot is permissions_snapshot
            assert restored_state.command_hooks.snapshot is hooks_snapshot
            assert restored_state.project_instructions.snapshot.active_directories == active
            assert "Bash" not in {entry["rule"] for entry in restored_state.permission_rules.list()["entries"]}
            reloaded = await server.ext_method("permissions/rules", {"sessionId": handle, "action": "reload"})
            assert "Bash" in {entry["rule"] for entry in reloaded["entries"]}
            await server.ext_method("hooks/commands", {"sessionId": handle, "action": "reload"})
            assert restored_state.command_hooks.snapshot is not hooks_snapshot

        other_work = tmp_path / "other workspace"
        other_work.mkdir()
        independent = await server.new_session(str(other_work), [], session_id="independent-session")
        independent_state = server._sessions[independent.session_id]
        assert independent_state.permission_rules.snapshot is not permissions_snapshot
        assert "Bash" in {entry["rule"] for entry in independent_state.permission_rules.list()["entries"]}
        assert nested.resolve() not in independent_state.project_instructions.snapshot.active_directories
    finally:
        release.touch()
        if attempt is not None:
            if not attempt.done():
                attempt.cancel()
            await asyncio.gather(attempt, return_exceptions=True)
        await server.aclose()


async def test_acp_disk_load_emits_resume_once_without_repeating_restore(tmp_path, monkeypatch):
    from box_agent.skill_runtime import SkillRuntime

    server, home, work = _server(tmp_path, monkeypatch)
    capture = tmp_path / "lifecycle-events.jsonl"
    command = command_script(tmp_path,
        "import json,sys\nfrom pathlib import Path\n"
        f"with Path({str(capture)!r}).open('a', encoding='utf-8') as stream:\n"
        "    stream.write(json.dumps(json.load(sys.stdin))+'\\n')\n",
        "record lifecycle")
    _write_json(home / "settings.json", {"hooks": definition("SessionStart", command)})
    log_restores, skill_restores = [], []
    prepare_resume = SessionLog.prepare_resume_projection
    restore_skills = SkillRuntime.arestore_records

    def record_log_restore(store, projection):
        log_restores.append(store.header["id"])
        return prepare_resume(store, projection)

    async def record_skill_restore(runtime, records):
        skill_restores.append(list(records))
        return await restore_skills(runtime, records)

    monkeypatch.setattr(SessionLog, "prepare_resume_projection", record_log_restore)
    monkeypatch.setattr(SkillRuntime, "arestore_records", record_skill_restore)
    restored_server = None
    try:
        opened = await server.new_session(str(work), [], session_id="reason-session")
        handle = opened.session_id
        event_session_id = server._sessions[handle].agent.session_id
        await server._sessions[handle].add_user_input("Persist this input exactly once.")
        assert log_restores == skill_restores == []
        reopened = await server.new_session(str(work), [], session_id="reason-session")
        assert reopened.session_id == handle
        assert len(log_restores) == len(skill_restores) == 1
        await server.aclose()

        restored_server, _, _ = _server(tmp_path, monkeypatch)
        response = await restored_server.load_session(str(work), handle, [])
        assert response.field_meta["replayed"] is True
        assert len(log_restores) == len(skill_restores) == 2
        users = [message for message in restored_server._sessions[handle].agent.messages if message.role == "user"]
        assert len(users) == 1 and users[0].content == "Persist this input exactly once."
        events = [json.loads(line) for line in capture.read_text(encoding="utf-8").splitlines()]
        assert [event["payload"]["reason"] for event in events] == ["startup", "reconfigure", "resume"]
        assert all(event["sessionId"] == event_session_id and event["runId"] == "" for event in events)
    finally:
        await server.aclose()
        if restored_server is not None:
            await restored_server.aclose()


@pytest.mark.parametrize("cancelled", [False, True])
async def test_acp_stop_wait_consumes_only_live_run_injections(tmp_path, monkeypatch, cancelled):
    model = TextModel()
    server, home, work = _server(tmp_path, monkeypatch, model=model)
    command, ready, release = stop_command_barrier(tmp_path)
    _write_json(home / "settings.json", {"hooks": definition("Stop", command)})
    running = None
    try:
        opened = await server.new_session(str(work), [], session_id="stop-session")
        state = server._sessions[opened.session_id]
        running = asyncio.create_task(server.prompt(
            opened.session_id, [{"type": "text", "text": "Complete the fixture task."}], turn_id="stop-turn",
        ))
        await wait_for_command_barrier(ready, running)
        pending = await server.ext_method("inject", {
            "sessionId": opened.session_id, "text": "ACP late additional input.", "injectionId": "late-acp",
        })
        assert pending == {"ok": True, "injectionId": "late-acp", "status": "pending"}
        if cancelled:
            await server.cancel(opened.session_id, turn_id="stop-turn", cancelReason="user")
        release.touch()
        response = await asyncio.wait_for(running, 5)
        if cancelled:
            assert response.stop_reason == "cancelled" and len(model.calls) == 1
            assert state.inject_queue.status("late-acp").value != "injected"
        else:
            assert response.stop_reason == "end_turn" and len(model.calls) == 2
            assert state.inject_queue.status("late-acp").value == "injected"
            assert any("ACP late additional input." in message.content for message in model.calls[1])
        assert not state.command_hooks._tasks
    finally:
        release.touch()
        if running is not None:
            if not running.done():
                running.cancel()
            await asyncio.gather(running, return_exceptions=True)
        await server.aclose()


async def test_acp_file_input_projects_nested_instructions_before_model_request(tmp_path, monkeypatch):
    model = TextModel()
    server, _, work = _server(tmp_path, monkeypatch, model=model)
    nested = work / "nested"
    nested.mkdir()
    source = nested / "data.txt"
    source.write_text("fixture content", encoding="utf-8")
    (nested / "AGENTS.md").write_text("ACP_NESTED_INPUT_RULE.", encoding="utf-8")
    try:
        opened = await server.new_session(str(work), [], session_id="file-session")
        response = await server.prompt(opened.session_id, [
            {"type": "text", "text": "Use this file."},
            {"type": "resource_link", "name": "data.txt", "uri": source.as_uri(), "mimeType": "text/plain"},
        ], turn_id="file-turn")
        assert response.stop_reason == "end_turn" and len(model.calls) == 1
        assert sum("ACP_NESTED_INPUT_RULE" in message.content for message in model.calls[0]) == 1
        state = server._sessions[opened.session_id]
        assert nested.resolve() in state.project_instructions.snapshot.active_directories
    finally:
        await server.aclose()
