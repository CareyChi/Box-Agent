"""Frozen task commands use the existing Session, CLI and injection paths."""

import asyncio
from copy import copy, deepcopy
import json
from types import SimpleNamespace

import pytest
import yaml

from box_agent.agent import Agent
from box_agent.agent_session import AgentSession
from box_agent.agent_service import AgentService
from box_agent.api import RunRequest, UserInput
from box_agent.cli_commands import CommandController
from box_agent.cli_input import prepare_input
from box_agent.custom_commands import CommandError, load_command_catalog
from box_agent.injections import InjectionStatus
from box_agent.invocation_capabilities import current_invocation_capabilities
from box_agent.schema import StreamEvent
from box_agent.tools.base import Tool, ToolResult


class Model:
    model = "parent-model"
    provider = "fixture"
    context_window = 64000
    max_output_tokens = 512
    auto_model_candidates = ({"model": "local-model", "contextWindow": 12000, "maxTokens": 256},)

    def __init__(self):
        self.requests = []

    def estimate_text_tokens(self, text):
        return max(1, len(text) // 4)

    def for_model(self, model, *, max_output_tokens=None):
        value = copy(self)
        value.model = model
        if max_output_tokens is not None:
            value.max_output_tokens = max_output_tokens
        return value

    async def generate_stream(self, messages, tools=None, **kwargs):
        self.requests.append({"model": self.model, "messages": deepcopy(messages),
                              "tools": list(tools or []), "options": kwargs})
        yield StreamEvent(type="text", delta="Fixture complete.")
        yield StreamEvent(type="finish", finish_reason="stop")


class Probe(Tool):
    description = "Fixture tool"
    parameters = {"type": "object", "properties": {}}

    def __init__(self, name):
        self._name = name

    @property
    def name(self):
        return self._name

    async def execute(self):
        return ToolResult(success=True, content="fixture")


def define(workspace, *, body="Frozen $ARGUMENTS", **fields):
    path = workspace / ".box-agent/commands/task-fixture.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("---\n" + yaml.safe_dump({"description": "A fixture task", **fields}) + "---\n" + body,
                    encoding="utf-8")
    return path


def session_at(workspace):
    model = Model()
    agent = Agent(model, tools=[Probe("allowed_probe"), Probe("blocked_probe")], enable_builtin_tools=False,
                  system_prompt="Fixed system policy.", workspace_dir=workspace)
    return AgentSession(agent), model


@pytest.fixture(autouse=True)
def private_home(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "home"))


async def drain(request, session):
    handle = await AgentService().start(request, session=session)
    async with handle:
        await handle.result()
    return handle


def test_run_request_optional_field_is_json_and_preserves_legacy_shape(tmp_path):
    original = RunRequest("run", "session", user_message="normal")
    assert "command_invocation" not in original.to_dict()
    define(tmp_path)
    value = UserInput.text("/task-fixture  中文\n", input_id="original")
    invocation = load_command_catalog(tmp_path).resolve(value)
    request = RunRequest("run", "session", user_input=value, command_invocation=invocation.snapshot())
    assert request.to_dict()["command_invocation"]["originalFingerprint"] == value.fingerprint()
    assert json.loads(json.dumps(request.to_dict()))["command_invocation"]["expandedInput"]["blocks"][0]["text"] == "Frozen  中文\n"
    with pytest.raises(ValueError, match="original run input"):
        RunRequest("run", "session", user_message="changed", command_invocation=invocation.snapshot())


async def test_command_runs_with_local_model_and_no_tools_then_parent_defaults_resume(tmp_path):
    define(tmp_path, model="local-model", **{"allowed-tools": []})
    session, model = session_at(tmp_path)
    try:
        first = UserInput.text("/task-fixture body", input_id="command-turn")
        await drain(RunRequest("one", "session", user_input=first), session)
        assert model.requests[0]["model"] == "local-model"
        assert model.requests[0]["tools"] == []
        record = next(message.input_facts for message in session.agent.messages if message.role == "user")
        assert record["fingerprint"] == first.fingerprint()
        assert record["commandInvocation"]["allowedTools"] == []
        assert session.agent.llm is model and model.model == "parent-model"
        assert not current_invocation_capabilities().groups
        await drain(RunRequest("two", "session", user_message="Ordinary next turn."), session)
        assert model.requests[-1]["model"] == "parent-model"
        assert {tool.name for tool in model.requests[-1]["tools"]} == {"allowed_probe", "blocked_probe"}
    finally:
        await session.aclose()


async def test_cli_command_outcome_freezes_full_input_without_reopening_definition(tmp_path):
    path = define(tmp_path, **{"allowed-tools": ["allowed_probe"]})
    attachment = tmp_path / "source.txt"
    attachment.write_text("existing attachment", encoding="utf-8")
    session, model = session_at(tmp_path)
    controller = object.__new__(CommandController)
    controller.workspace, controller.attachments, controller.session = tmp_path, [str(attachment)], session
    raw = "  /task-fixture  保留引号 \"x\"  \n"
    try:
        outcome = await controller.dispatch(raw)
        assert outcome.prompt == raw and outcome.command_invocation is not None
        original = prepare_input(raw, tmp_path, controller.attachments)
        assert outcome.command_invocation["originalFingerprint"] == original.fingerprint()
        path.write_text("---\nmodel: not-authorized\n---\nChanged body", encoding="utf-8")
        await drain(RunRequest("one", "session", user_input=original,
                               command_invocation=outcome.command_invocation), session)
        assert {tool.name for tool in model.requests[-1]["tools"]} == {"allowed_probe"}
        facts = next(message.input_facts for message in session.agent.messages if message.role == "user")
        assert facts["blocks"][0]["text"] == "Frozen  保留引号 \"x\"  \n"
        assert facts["blocks"][1]["type"] == "resource_link"
        assert "Changed body" not in str(model.requests)
    finally:
        await session.aclose()


async def test_invalid_command_model_fails_before_history_or_input_hook(tmp_path):
    define(tmp_path, model="not-authorized")
    session, model = session_at(tmp_path)
    try:
        with pytest.raises(ValueError, match="outside"):
            await session.add_user_input("/task-fixture anything")
        assert len(session.agent.messages) == 1 and not model.requests
        assert not session._preparing_input
    finally:
        await session.aclose()


async def test_accepted_input_replay_does_not_reload_changed_command(tmp_path, monkeypatch):
    path = define(tmp_path)
    session, _ = session_at(tmp_path)
    value = UserInput.text("/task-fixture accepted", input_id="same-input")
    try:
        await session.add_user_input(value)
        saved = deepcopy(session.agent.messages[-1].input_facts)
        path.write_text("---\nunknown: broken\n---\nnew", encoding="utf-8")
        async def forbidden(*args, **kwargs):
            raise AssertionError("an accepted input reread the command catalog")
        monkeypatch.setattr("box_agent.custom_commands.aload_command_catalog", forbidden)
        await session.add_user_input(value)
        assert len(session.agent.messages) == 2 and session.agent.messages[-1].input_facts == saved
        with pytest.raises(ValueError, match="TURN_IDEMPOTENCY_CONFLICT"):
            await session.add_user_input(UserInput.text("changed", input_id="same-input"))
    finally:
        await session.aclose()


async def test_service_replay_returns_accepted_handle_without_source_revalidation(tmp_path, monkeypatch):
    define(tmp_path)
    session, model = session_at(tmp_path)
    request = RunRequest("same-request", "session", user_message="/task-fixture original")
    try:
        handle = await drain(request, session)
        async def forbidden(*args, **kwargs):
            raise AssertionError("an accepted run reopened a mutable source")
        monkeypatch.setattr(session.agent.skill_runtime, "avalidate_references", forbidden)
        repeated = await AgentService().start(request, session=session)
        assert repeated is handle and len(model.requests) == 1
    finally:
        await session.aclose()


@pytest.mark.parametrize("fields", [{"model": "local-model"}, {"allowed-tools": []}])
async def test_active_command_options_reject_before_enqueue(tmp_path, fields):
    define(tmp_path, **fields)
    session, _ = session_at(tmp_path)
    try:
        with pytest.raises(CommandError) as caught:
            await session.agent.ainject(UserInput.text("/task-fixture later", input_id="injected"))
        assert caught.value.code == "COMMAND_REQUIRES_NEW_TURN"
        assert session.agent.inject_queue.empty()
        assert len(session.agent.messages) == 1
    finally:
        await session.aclose()


async def test_body_only_command_supplement_freezes_and_cancellation_keeps_receipt(tmp_path):
    define(tmp_path)
    session, _ = session_at(tmp_path)
    try:
        value = UserInput.text("/task-fixture live", input_id="supplement")
        receipt = await session.agent.ainject(value)
        assert receipt["status"] == "pending"
        assert session.agent.inject_queue.cancel("supplement")
        replay = await session.agent.ainject(value)
        assert replay["deduplicated"] and replay["status"] == InjectionStatus.CANCELLED.value
        assert len(session.agent.messages) == 1
    finally:
        await session.aclose()


def test_cli_mcp_reference_is_not_misclassified_as_file_attachment(tmp_path):
    value = 'Read @docs:fixture://body and @"docs:fixture://body with spaces"'
    assert prepare_input(value, tmp_path) == value
