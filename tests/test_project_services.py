import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from box_agent.agent import Agent
from box_agent.agent_session import AgentSession
from box_agent.api.input import UserInput
from box_agent.cli_commands import CommandController, SessionSwitch
from box_agent.cli_settings import CLISettings, save_settings
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.project_approvals import ProjectApprovalStore
from box_agent.project_instructions import bind_project_instructions, project_request_messages
from box_agent.schema import FunctionCall, LLMResponse, Message, StreamEvent, ToolCall
from box_agent.session_context import HostBindings, SessionOptions
from box_agent.session_control import manage_project_instructions, manage_session_rules
from box_agent.session_log import SessionLog
from box_agent.settings_store import read_settings_layers, update_settings
from box_agent.tools.file_tools import ReadTool, WriteTool
from box_agent.tools.sub_agent_tool import SubAgentTool
from tests.test_command_hooks import command_script, definition, record_command_hooks, runtime_at


class TextModel:
    context_window = 128000
    max_output_tokens = 1000
    model = "fixture-model"

    def __init__(self):
        self.calls = []

    async def generate_stream(self, messages, tools=None, **kwargs):
        self.calls.append([message.model_copy(deep=True) for message in messages])
        yield StreamEvent(type="text", delta="Complete.")
        yield StreamEvent(type="finish", finish_reason="stop")

    async def generate(self, messages, tools=None, **kwargs):
        return LLMResponse(content="Complete.", finish_reason="stop")


async def open_session(tmp_path, monkeypatch, *, settings=None, snapshot=None, model=None, session_log=None,
                       session_id="fixture-session"):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir(exist_ok=True)
    work.mkdir(exist_ok=True)
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    if settings is not None:
        update_settings(lambda raw: {**raw, **settings}, workspace=work, home=home)
    config = Config(llm=LLMConfig(api_key="fixture"), agent=AgentConfig(enable_memory=False),
                    tools=ToolsConfig(enable_mcp=False, enable_skills=False))
    session = await AgentSession.open(config=config,
        options=SessionOptions(profile="python", workspace_dir=work,
            state={"session_id": session_id, "project_service_snapshot": snapshot}),
        host=HostBindings(llm_client=model or TextModel(), tools=[ReadTool(str(work), allow_full_access=False),
                          WriteTool(str(work), allow_full_access=False)], system_prompt="Fixed system contract.",
                          session_log=session_log))
    return session, home, work


def controller_for(session, work):
    return CommandController(session=session, workspace=work, settings=CLISettings(),
        terminal=SimpleNamespace(), renderer=SimpleNamespace(usage={}, verbose=False),
        config_path=work / "config.yaml", session_id=session.agent.session_id)


@pytest.mark.asyncio
async def test_session_lifecycle_prompt_and_internal_continuation_hooks(tmp_path, monkeypatch):
    marker = tmp_path / "events.jsonl"
    command = command_script(tmp_path, "import json,sys\nfrom pathlib import Path\n"
        f"with Path({str(marker)!r}).open('a', encoding='utf-8') as stream:\n"
        "    stream.write(json.dumps(json.loads(sys.stdin.buffer.read().decode('utf-8')), ensure_ascii=False)+'\\n')\n")
    hooks = {event: definition(event, command)[event]
             for event in ("SessionStart", "SessionEnd", "UserPromptSubmit")}
    session, _, _ = await open_session(tmp_path, monkeypatch, settings={"hooks": hooks})
    from box_agent.api.input import UserInput
    value = UserInput.text("用户输入", input_id="initial-input")
    try:
        await session.add_user_input(value)
        await session.agent.aadd_user_message("internal continuation", _submit_hook=False)
        assert len(session.agent.messages) == 3
    finally:
        await session.aclose()
    await session.aclose()
    events = [json.loads(line) for line in marker.read_text(encoding="utf-8").splitlines()]
    assert [item["event"] for item in events] == ["SessionStart", "UserPromptSubmit", "SessionEnd"]
    assert events[1]["payload"]["text"] == "用户输入"
    assert events[1]["payload"]["inputId"] == value.input_id
    assert events[1]["payload"]["inputFingerprint"] == value.fingerprint()
    assert all(item["runId"] == "" for item in events)
    assert events[0]["payload"]["reason"] == "startup"
    assert events[-1]["payload"]["reason"] == "close"


@pytest.mark.asyncio
async def test_first_user_save_keeps_one_legacy_session_start(tmp_path, monkeypatch):
    home = tmp_path / "home"
    legacy_path = home / "config" / "cli-settings.json"
    legacy_path.parent.mkdir(parents=True)
    legacy_values = {
        "theme": "light",
        "hooks": definition("SessionStart", "legacy-hook"),
        "future": {"nested": ["保留", {"enabled": True}]},
    }
    legacy_bytes = (json.dumps(legacy_values, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    legacy_path.write_bytes(legacy_bytes)
    assert not (home / "settings.json").exists()
    calls = record_command_hooks(monkeypatch)
    session, home, work = await open_session(tmp_path, monkeypatch, session_id="legacy-session")
    try:
        snapshot = session.command_hooks.snapshot
        assert [entry.scope for entry in snapshot.entries] == ["legacy_user"]
        assert [(command, document["event"], document["sessionId"]) for command, document in calls] == [
            ("legacy-hook", "SessionStart", "legacy-session"),
        ]
        path = save_settings({"theme": "dark"}, workspace=work, home=home)
        migrated = json.loads(path.read_text(encoding="utf-8"))
        assert migrated == {**legacy_values, "theme": "dark"}
        assert [(layer.scope, layer.values) for layer in read_settings_layers(work, home=home)] == [
            ("legacy_user", legacy_values), ("user", migrated), ("project", {}), ("local", {}),
        ]
        save_settings({"verbose": True}, workspace=work, home=home)
        assert json.loads(path.read_text(encoding="utf-8")) == {**migrated, "verbose": True}
        assert legacy_path.read_bytes() == legacy_bytes
        assert session.command_hooks.snapshot is snapshot
        assert [entry.scope for entry in session.command_hooks.snapshot.entries] == ["legacy_user"]
        assert len(calls) == 1
    finally:
        await session.aclose()

    previous_count = len(calls)
    migrated_session, _, _ = await open_session(tmp_path, monkeypatch, session_id="migrated-session")
    try:
        assert len(calls) == previous_count + 1
        assert [(command, document["event"], document["sessionId"]) for command, document in calls] == [
            ("legacy-hook", "SessionStart", "legacy-session"),
            ("legacy-hook", "SessionStart", "migrated-session"),
        ]
        assert [entry.scope for entry in migrated_session.command_hooks.snapshot.entries] == ["user"]
        assert legacy_path.read_bytes() == legacy_bytes
    finally:
        await migrated_session.aclose()


@pytest.mark.asyncio
async def test_prompt_hook_blocks_before_history_and_sync_api_cannot_bypass(tmp_path, monkeypatch):
    command = command_script(tmp_path, "import sys\nsys.stderr.write('blocked input')\nsys.exit(2)\n")
    session, _, _ = await open_session(tmp_path, monkeypatch, settings={"hooks": definition("UserPromptSubmit", command)})
    try:
        with pytest.raises(RuntimeError, match="HOOK_DENIED"):
            await session.add_user_input("rejected input")
        with pytest.raises(ValueError, match="aadd_user_input"):
            session.agent.add_user_message("sync bypass")
        assert len(session.agent.messages) == 1
    finally:
        await session.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("overridden", [False, True])
async def test_lazy_sync_prompt_guard_uses_effective_legacy_source(tmp_path, monkeypatch, overridden):
    home, work = tmp_path / "home", tmp_path / "work"
    work.mkdir()
    (home / "config").mkdir(parents=True)
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    (home / "config" / "cli-settings.json").write_text(json.dumps({
        "hooks": definition("UserPromptSubmit", "echo legacy"),
    }), encoding="utf-8")
    (home / "settings.json").write_text(json.dumps(
        {"hooks": {}} if overridden else {"theme": "dark"}), encoding="utf-8")
    agent = Agent(TextModel(), "system", [], workspace_dir=str(work),
        enable_builtin_tools=False, deferred_mcp_loading_enabled=False)
    try:
        for initialized in (False, True):
            if initialized:
                await agent._ensure_project_services()
            if overridden:
                agent.add_user_input("ordinary input")
            else:
                with pytest.raises(ValueError, match="aadd_user_input"):
                    agent.add_user_input("ordinary input")
        assert sum(message.role == "user" for message in agent.messages) == (2 if overridden else 0)
    finally:
        await agent.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("approved", [False, True])
@pytest.mark.parametrize("scope", ["project", "local"])
async def test_lazy_sync_prompt_guard_uses_project_approval(tmp_path, monkeypatch, approved, scope):
    runtime = await runtime_at(tmp_path, definition("UserPromptSubmit", "echo project"), scope)
    monkeypatch.setenv("BOX_AGENT_HOME", str(runtime.home))
    entry = runtime.snapshot.entries[0]
    if approved:
        await runtime.approvals.set_approved(entry.target, True)
    await runtime.close()
    agent = Agent(TextModel(), "system", [], workspace_dir=str(runtime.workspace),
        enable_builtin_tools=False, deferred_mcp_loading_enabled=False)
    load = ProjectApprovalStore.load
    try:
        for initialized in (False, True):
            if initialized:
                await agent._ensure_project_services()
                await runtime.approvals.set_approved(entry.target, not approved)
            reads = []

            def observe_load(cls, workspace, *, home=None):
                if initialized:
                    pytest.fail("Initialized Hook state must not reread approvals")
                reads.append(Path(workspace).resolve())
                return load(workspace, home=home)

            with monkeypatch.context() as guard:
                guard.setattr(ProjectApprovalStore, "load", classmethod(observe_load))
                if approved:
                    with pytest.raises(ValueError, match="aadd_user_input"):
                        agent.add_user_input("ordinary input")
                else:
                    agent.add_user_input("ordinary input")
            assert reads == ([] if initialized else [runtime.workspace.resolve()])
        assert sum(message.role == "user" for message in agent.messages) == (0 if approved else 2)
    finally:
        await agent.aclose()


@pytest.mark.parametrize("namespace,requires_async", [
    ("user", True),
    ("legacy", True),
    ("masked_legacy", False),
    ("other_user_event", False),
])
async def test_sync_prompt_namespace_selection_does_not_read_approvals(
    tmp_path, monkeypatch, namespace, requires_async,
):
    home, work = tmp_path / "home", tmp_path / "work"
    (home / "config").mkdir(parents=True)
    work.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    prompt_hooks = definition("UserPromptSubmit", "echo prompt")
    legacy = None if namespace == "user" else prompt_hooks
    user = {
        "user": {"hooks": prompt_hooks},
        "legacy": {"theme": "dark"},
        "masked_legacy": {"hooks": {}},
        "other_user_event": {"hooks": definition("SessionEnd", "echo end")},
    }[namespace]
    (home / "config" / "cli-settings.json").write_text(json.dumps({"hooks": legacy}), encoding="utf-8")
    (home / "settings.json").write_text(json.dumps(user), encoding="utf-8")
    calls = record_command_hooks(monkeypatch)
    agent = Agent(TextModel(), "system", [], workspace_dir=str(work),
        enable_builtin_tools=False, deferred_mcp_loading_enabled=False)
    value = UserInput.text("ordinary input", input_id="pure-namespace")

    def unexpected_load(cls, workspace, *, home=None):
        pytest.fail("Selecting a user or legacy Hook namespace must not read approvals")

    try:
        with monkeypatch.context() as guard:
            guard.setattr(ProjectApprovalStore, "load", classmethod(unexpected_load))
            if requires_async:
                with pytest.raises(ValueError, match="aadd_user_input"):
                    agent.add_user_input(value)
                assert agent.accepted_input(value) is None
                assert len(agent.messages) == 1
            else:
                agent.add_user_input(value)
                assert agent.accepted_input(value)["id"] == value.input_id
        assert calls == []
    finally:
        await agent.aclose()


@pytest.mark.parametrize("scope", ["project", "local"])
async def test_sync_prompt_guard_does_not_read_approval_for_unrelated_project_hook(tmp_path, monkeypatch, scope):
    runtime = await runtime_at(tmp_path, definition("SessionEnd", "echo project"), scope)
    monkeypatch.setenv("BOX_AGENT_HOME", str(runtime.home))
    await runtime.close()
    agent = Agent(TextModel(), "system", [], workspace_dir=str(runtime.workspace),
        enable_builtin_tools=False, deferred_mcp_loading_enabled=False)

    def unexpected_load(cls, workspace, *, home=None):
        pytest.fail("An unrelated project Hook does not require prompt approval lookup")

    try:
        with monkeypatch.context() as guard:
            guard.setattr(ProjectApprovalStore, "load", classmethod(unexpected_load))
            agent.add_user_input("ordinary input")
        assert sum(message.role == "user" for message in agent.messages) == 1
    finally:
        await agent.aclose()


@pytest.mark.parametrize("scope", ["project", "local"])
async def test_sync_prompt_guard_preserves_strict_approval_read_failure(tmp_path, monkeypatch, scope):
    runtime = await runtime_at(tmp_path, definition("UserPromptSubmit", "echo project"), scope)
    monkeypatch.setenv("BOX_AGENT_HOME", str(runtime.home))
    await runtime.close()
    agent = Agent(TextModel(), "system", [], workspace_dir=str(runtime.workspace),
        enable_builtin_tools=False, deferred_mcp_loading_enabled=False)
    value = UserInput.text("unaccepted input", input_id="approval-read-failure")
    failure = OSError("approval read failed")

    def fail_load(cls, workspace, *, home=None):
        raise failure

    try:
        with monkeypatch.context() as guard:
            guard.setattr(ProjectApprovalStore, "load", classmethod(fail_load))
            with pytest.raises(OSError) as raised:
                agent.add_user_input(value)
        assert raised.value is failure
        assert agent.accepted_input(value) is None
        assert len(agent.messages) == 1
    finally:
        await agent.aclose()


@pytest.mark.asyncio
async def test_sync_file_input_requires_preparation_and_preserves_accepted_idempotence(tmp_path, monkeypatch):
    model = TextModel()
    session, _, work = await open_session(tmp_path, monkeypatch, model=model)
    local = work / "src"
    local.mkdir()
    (local / "AGENTS.md").write_text("SCOPED_RESOURCE_RULE", encoding="utf-8")
    target = local / "note.txt"
    target.write_text("attachment evidence", encoding="utf-8")
    value = UserInput(({"type": "text", "text": "Summarize the attachment"},
        {"type": "resource_link", "uri": target.as_uri(), "name": target.name, "mimeType": "text/plain"}),
        input_id="scoped-file-input")
    try:
        with pytest.raises(ValueError, match="aadd_user_input"):
            session.agent.add_user_input(value)
        assert session.agent.accepted_input(value) is None
        assert len(session.agent.messages) == 1
        await session.add_user_input(value)
        assert session.agent.accepted_input(value) is not None
        assert [event async for event in session.run_events()]
        assert "SCOPED_RESOURCE_RULE" in model.calls[0][0].content
        target.unlink()
        before = list(session.agent.messages)
        session.agent.add_user_input(value)
        assert session.agent.messages == before
    finally:
        await session.aclose()


@pytest.mark.asyncio
async def test_same_id_reopen_inherits_permission_snapshot_and_command_hooks(tmp_path, monkeypatch):
    session, home, work = await open_session(tmp_path, monkeypatch)
    original = session.permission_rules.snapshot
    update_settings(lambda raw: {**raw, "permissions": {"allow": ["Bash"]}}, workspace=work, home=home)
    switch = SessionSwitch(session.agent.session_id, previous_session=session)
    await session.aclose()
    restored, _, _ = await open_session(tmp_path, monkeypatch, snapshot=switch.project_services)
    try:
        assert restored.permission_rules.snapshot is original
        assert restored.permission_rules.list()["entries"] == []
        assert restored.command_hooks is not session.command_hooks
        await manage_session_rules(restored, "permissions", "reload")
        assert restored.permission_rules.invocation_rules().allowed[0].text == "Bash"
    finally:
        await restored.aclose()


@pytest.mark.asyncio
async def test_hook_reload_replaces_provider_and_runs_through_managed_loop(tmp_path, monkeypatch):
    marker = tmp_path / "stop.json"
    command = command_script(tmp_path, f"from pathlib import Path\nPath({str(marker)!r}).write_text('ran')\n")
    session, home, work = await open_session(tmp_path, monkeypatch)
    try:
        update_settings(lambda raw: {**raw, "hooks": definition("Stop", command)}, workspace=work, home=home)
        loaded = await manage_session_rules(session, "hooks", "reload")
        assert loaded["entries"][0]["command"] == command
        await session.add_user_input("Do one turn")
        events = [event async for event in session.run_events()]
        assert events and marker.read_text() == "ran"
    finally:
        await session.aclose()


@pytest.mark.asyncio
async def test_cli_commands_use_shared_services_and_refuse_active_mutation(tmp_path, monkeypatch, capsys):
    session, _, work = await open_session(tmp_path, monkeypatch)
    try:
        controller = controller_for(session, work)
        update_settings(lambda raw: {**raw, "permissions": {"allow": ["Write"]}}, workspace=work, scope="local")
        assert (await controller.dispatch("/permissions rules reload")).handled
        entry = session.permission_rules.list()["entries"][0]
        await controller.dispatch(f"/permissions rules approve {entry['id']}")
        assert session.permission_rules.list()["entries"][0]["active"]
        await controller.dispatch("/hooks commands list")
        await controller.dispatch("/memory instructions list")
        source = next(item for item in (await session.project_instructions.list_sources())["sources"]
                      if item["path"] == str(work / "AGENTS.md"))
        replacement = work / "new-content.txt"
        replacement.write_text("Follow the local convention.\n", encoding="utf-8")
        await controller.dispatch(f"/memory instructions set {source['id']} new-content.txt")
        assert (work / "AGENTS.md").read_text() == "Follow the local convention.\n"
        session.turn_active = True
        with pytest.raises(RuntimeError, match="active turn"):
            await controller.dispatch("/permissions rules reload")
        with pytest.raises(RuntimeError, match="active turn"):
            await controller.dispatch(f"/memory instructions set {source['id']} new-content.txt")
    finally:
        session.turn_active = False
        await session.aclose()
    assert '"generation"' in capsys.readouterr().out


@pytest.mark.asyncio
async def test_cli_instruction_set_uses_bounded_read_and_keeps_original(tmp_path, monkeypatch):
    session, _, work = await open_session(tmp_path, monkeypatch)
    try:
        controller = controller_for(session, work)
        source = next(item for item in (await session.project_instructions.list_sources())["sources"]
                      if item["path"] == str(work / "AGENTS.md"))
        (work / "large.txt").write_bytes(b"x" * (64 * 1024 + 1))
        with pytest.raises(ValueError, match="64 KiB"):
            await controller.dispatch(f"/memory instructions set {source['id']} large.txt")
        assert not (work / "AGENTS.md").exists()
    finally:
        await session.aclose()


@pytest.mark.asyncio
async def test_acp_host_endpoints_use_session_service_and_validate_revision(tmp_path, monkeypatch):
    from acp import RequestError
    from box_agent.acp import BoxACPAgent

    (tmp_path / "AGENTS.md").write_text("Ancestor rule remains read-only.", encoding="utf-8")
    session, _, work = await open_session(tmp_path, monkeypatch)
    acp = object.__new__(BoxACPAgent)
    acp._closing = False
    acp._sessions = {"handle": session}
    try:
        assert (await acp._dispatch_ext_method("permissions/rules", {"sessionId": "handle"}))["generation"] == 1
        assert (await acp._dispatch_ext_method("hooks/commands", {"sessionId": "handle"}))["entries"] == []
        sources = await acp._dispatch_ext_method("project/instructions/list", {"sessionId": "handle"})
        ancestor = next(item for item in sources["sources"] if item["path"] == str(tmp_path / "AGENTS.md"))
        with pytest.raises(RequestError) as read_only:
            await acp._dispatch_ext_method("project/instructions/write", {"sessionId": "handle", "id": ancestor["id"],
                "content": "not authorized", "expectedRevision": ancestor["revision"]})
        assert read_only.value.code == -32602
        assert read_only.value.data["code"] == "PROJECT_INSTRUCTION_READ_ONLY"
        source = next(item for item in sources["sources"] if item["path"] == str(work / "AGENTS.md"))
        request = {"sessionId": "handle", "id": source["id"]}
        with pytest.raises(RequestError):
            await acp._dispatch_ext_method("project/instructions/write", {**request, "content": "missing CAS"})
        await acp._dispatch_ext_method("project/instructions/write", {**request, "content": "new rule", "expectedRevision": None})
        loaded = await acp._dispatch_ext_method("project/instructions/read", request)
        assert loaded["content"] == "new rule"
        with pytest.raises(RequestError) as conflict:
            await acp._dispatch_ext_method("project/instructions/write", {**request, "content": "stale", "expectedRevision": None})
        assert conflict.value.code == -32000
        assert conflict.value.data["code"] == "PROJECT_INSTRUCTION_CONFLICT"
        from box_agent.project_instructions import ProjectInstructionError
        async def fail_write(*args, **kwargs):
            raise ProjectInstructionError("PROJECT_INSTRUCTION_WRITE_FAILED", "fixture disk failure")
        monkeypatch.setattr(session.project_instructions, "write_source", fail_write)
        with pytest.raises(RequestError) as failed_write:
            await acp._dispatch_ext_method("project/instructions/write", {**request, "content": "new", "expectedRevision": loaded["revision"]})
        assert failed_write.value.code == -32000
        assert failed_write.value.data["code"] == "PROJECT_INSTRUCTION_WRITE_FAILED"
        session._prompt_in_progress = True
        with pytest.raises(RequestError) as busy:
            await acp._dispatch_ext_method("permissions/rules", {"sessionId": "handle", "action": "reload"})
        assert busy.value.data["code"] == "SESSION_BUSY"
    finally:
        await session.aclose()


@pytest.mark.asyncio
async def test_acp_rebind_and_dormant_wakeup_preserve_permission_snapshot(tmp_path, monkeypatch):
    from box_agent.acp import BoxACPAgent
    from tests.test_acp import DummyConn

    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    config = Config(llm=LLMConfig(api_key="fixture"), agent=AgentConfig(enable_memory=False),
                    tools=ToolsConfig(enable_mcp=False, enable_skills=False, enable_sub_agent=False))
    server = BoxACPAgent(DummyConn(), config, TextModel(), [], "Fixed system contract.")
    try:
        first = await server.new_session(str(work), [], session_id="unchanged-session")
        initial = server._sessions[first.session_id].permission_rules.snapshot
        update_settings(lambda raw: {**raw, "permissions": {"allow": ["Bash"]}}, workspace=work, home=home)
        second = await server.new_session(str(work), [], session_id="unchanged-session")
        state = server._sessions[second.session_id]
        assert state.permission_rules.snapshot is initial
        await server._start_retirement(second.session_id, state, idle=True)
        cached = server._project_service_snapshots[second.session_id]
        assert cached["permissions"].notify_permission is None
        awakened = await server._bound_session(second.session_id)
        assert awakened.permission_rules.snapshot is initial
        assert awakened.permission_rules.list()["entries"] == []
        await server.ext_method("permissions/rules", {"sessionId": second.session_id, "action": "reload"})
        assert awakened.permission_rules.invocation_rules().allowed[0].text == "Bash"
    finally:
        await server.aclose()


@pytest.mark.asyncio
async def test_authorized_file_tools_activate_scoped_instructions_before_first_write(tmp_path, monkeypatch):
    session, _, work = await open_session(tmp_path, monkeypatch)
    local = work / "src"
    local.mkdir()
    (local / "AGENTS.md").write_text("Keep this subtree ASCII-only.", encoding="utf-8")
    try:
        with bind_project_instructions(session.project_instructions):
            initial = await project_request_messages([Message(role="system", content="Fixed system contract.")])
            assert "ASCII-only" not in initial[0].content
            result = await session.agent.tools["write_file"].execute("src/new.txt", "ASCII content")
            assert not result.success and result.raw_output["code"] == "PROJECT_INSTRUCTIONS_CHANGED"
            assert not (local / "new.txt").exists()
            projected = await project_request_messages(initial)
            assert projected[0].content.count("ASCII-only") == 1
            assert (await session.agent.tools["write_file"].execute("src/new.txt", "ASCII content")).success
            read = await session.agent.tools["read_file"].execute("src/AGENTS.md")
            assert read.raw_output["context_resource"]["resource_class"] == "instruction_pinned"
    finally:
        await session.aclose()


@pytest.mark.asyncio
async def test_instruction_refresh_projects_current_text_without_rewriting_history(tmp_path, monkeypatch):
    model = TextModel()
    work = tmp_path / "work"
    work.mkdir()
    log_root = tmp_path / "logs"
    log = SessionLog.create(log_root, session_id="fixture-session", cwd=work)
    try:
        session, _, work = await open_session(tmp_path, monkeypatch, model=model, session_log=log)
        try:
            original_system = session.agent.messages[0].content
            first_log = None
            for content in ("First project rule", "Replacement project rule"):
                (work / "AGENTS.md").write_text(content, encoding="utf-8")
                await session.add_user_input("Read current instructions")
                assert [event async for event in session.run_events()]
                assert content in model.calls[-1][0].content
                headers = [event["data"]["header"]["system"] for event in log.events
                           if event["type"] == "request/header"]
                assert headers == [call[0].content for call in model.calls]
                if first_log is None:
                    first_log = log.path.read_bytes()
                else:
                    assert log.path.read_bytes().startswith(first_log)
            assert "First project rule" not in model.calls[-1][0].content
            assert session.agent.messages[0].content == original_system
        finally:
            await session.aclose()
    finally:
        log.close()
    reopened = SessionLog.open(log_root, session_id="fixture-session", cwd=work)
    try:
        headers = [event["data"]["header"]["system"] for event in reopened.events
                   if event["type"] == "request/header"]
        assert len(headers) == 2
        assert headers == [call[0].content for call in model.calls]
        assert "First project rule" in headers[0]
        assert "Replacement project rule" in headers[1]
    finally:
        reopened.close()


@pytest.mark.asyncio
async def test_child_request_headers_follow_instruction_refresh_between_steps(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    (work / "AGENTS.md").write_text("First child rule", encoding="utf-8")
    (work / "notes.txt").write_text("A fictional note.", encoding="utf-8")

    class UpdatingModel(TextModel):
        async def generate_stream(self, messages, **kwargs):
            self.calls.append([message.model_copy(deep=True) for message in messages])
            if len(self.calls) == 1:
                (work / "AGENTS.md").write_text("Replacement child rule", encoding="utf-8")
                yield StreamEvent(type="finish", finish_reason="tool_calls", tool_calls=[ToolCall(
                    id="read-note", type="function",
                    function=FunctionCall(name="read_file", arguments={"path": "notes.txt"}),
                )])
            else:
                yield StreamEvent(type="text", delta="Complete.")
                yield StreamEvent(type="finish", finish_reason="stop")

    model = UpdatingModel()
    log_root = tmp_path / "logs"
    log = SessionLog.create(log_root, session_id="fixture-session", cwd=work)
    try:
        session, _, _ = await open_session(tmp_path, monkeypatch, model=model, session_log=log)
        try:
            original_system = session.agent.messages[0].content
            tool = SubAgentTool(llm=model, parent_tools=session.agent.tools, workspace_dir=str(work),
                                parent_system_prompt="Fixed child contract.")
            tool.set_parent_session_log(log)
            with bind_project_instructions(session.project_instructions):
                result = await tool.execute(task="Read the fictional note.", required_tools=["read_file"], skills=[])
            assert result.success, result.error
            assert result.raw_output["strategy"] == "general_loop"
            assert len(model.calls) == 2
            assert session.agent.messages[0].content == original_system
            child = SessionLog.open(log_root, session_id=result.raw_output["child_session_id"], cwd=work)
            try:
                headers = [event["data"]["header"]["system"] for event in child.events
                           if event["type"] == "request/header"]
                assert headers == [call[0].content for call in model.calls]
                assert "First child rule" in headers[0]
                assert "Replacement child rule" in headers[1]
                assert "First child rule" not in headers[1]
            finally:
                child.close()
        finally:
            await session.aclose()
    finally:
        log.close()


@pytest.mark.parametrize("legacy_hooks,user_values,error", [
    (definition("UserPromptSubmit", "legacy-unused"), {"hooks": {}}, None),
    (None, {"hooks": {}}, None),
    (definition("UserPromptSubmit", "legacy-unused"), {}, "aadd_user_input"),
    ({}, {"hooks": None}, "Invalid command Hook event mapping"),
])
async def test_fresh_sync_sdk_uses_selected_hook_namespace(
    tmp_path, monkeypatch, legacy_hooks, user_values, error,
):
    from box_agent.agent import Agent
    from box_agent.api.input import UserInput

    home, work = tmp_path / "home", tmp_path / "workspace"
    (home / "config").mkdir(parents=True)
    work.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    (home / "config" / "cli-settings.json").write_text(
        json.dumps({"hooks": legacy_hooks}), encoding="utf-8",
    )
    (home / "settings.json").write_text(json.dumps(user_values), encoding="utf-8")
    calls = record_command_hooks(monkeypatch)
    agent = Agent(llm_client=TextModel(), system_prompt="Selected Hook namespace.",
                  tools=[], workspace_dir=str(work), enable_builtin_tools=False)
    try:
        value = UserInput.text("fresh input", input_id="fresh-input")
        if error is not None:
            with pytest.raises(ValueError, match=error):
                agent.add_user_input(value)
            assert agent.accepted_input(value) is None
            assert len(agent.messages) == 1
        else:
            agent.add_user_input(value)
            assert agent.accepted_input(value)["id"] == "fresh-input"
        if error != "Invalid command Hook event mapping":
            await agent._ensure_project_services()
            initialized = UserInput.text("initialized input", input_id="initialized-input")
            if error is not None:
                with pytest.raises(ValueError, match=error):
                    agent.add_user_input(initialized)
                assert agent.accepted_input(initialized) is None
            else:
                agent.add_user_input(initialized)
                assert agent.accepted_input(initialized)["id"] == "initialized-input"
        assert calls == []
    finally:
        await agent.aclose()


async def test_sync_sdk_file_input_requires_async_admission_before_project_projection(tmp_path, monkeypatch):
    from copy import deepcopy
    from box_agent.agent import Agent
    from box_agent.api.input import UserInput

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "home"))
    work = tmp_path / "workspace"
    local = work / "nested"
    local.mkdir(parents=True)
    source = local / "data.txt"
    source.write_text("fixture data", encoding="utf-8")
    (local / "AGENTS.md").write_text("NESTED_INPUT_RULE: preserve the source.", encoding="utf-8")
    model = TextModel()
    agent = Agent(llm_client=model, system_prompt="File input admission.",
                  tools=[], workspace_dir=str(work), enable_builtin_tools=False)
    value = UserInput((
        {"type": "text", "text": "Use this file."},
        {"type": "resource_link", "name": "data.txt", "uri": source.as_uri(), "mimeType": "text/plain"},
    ), input_id="file-input")
    try:
        with pytest.raises(ValueError, match="aadd_user_input"):
            agent.add_user_input(value)
        assert agent.accepted_input(value) is None
        assert len(agent.messages) == 1 and model.calls == []

        await agent.aadd_user_input(value)
        accepted = deepcopy(agent.accepted_input(value))
        assert accepted["context"]["files"][0]["path"] == str(source.resolve())
        events = [event async for event in agent.run_events()]
        assert events and len(model.calls) == 1
        assert sum("NESTED_INPUT_RULE" in message.content for message in model.calls[0]) == 1
        source.unlink()
        count = len(agent.messages)
        agent.add_user_input(value)
        assert len(agent.messages) == count
        assert agent.accepted_input(value) == accepted
        agent.add_user_message("plain text remains available")
        assert agent.messages[-1].content == "plain text remains available"
    finally:
        await agent.aclose()


def test_project_service_event_reason_is_keyword_only_and_validated():
    from inspect import Parameter, signature

    field = signature(SessionOptions).parameters["project_service_start_reason"]
    assert field.kind is Parameter.KEYWORD_ONLY and field.default is None
    for invalid in ("close", "", [], 1):
        with pytest.raises(ValueError, match="project_service_start_reason"):
            SessionOptions(project_service_start_reason=invalid)
