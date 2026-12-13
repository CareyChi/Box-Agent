"""Custom commands advertised and consumed by the production ACP and CLI processes."""

import asyncio
from hashlib import sha256
import json

import pytest
import yaml

from box_agent.api.input import UserInput
from tests.acp_host.probe import AcpHostProbe, RpcError, default_acp_command
from tests.test_cli_experience_process import terminal_process


def write_command(directory, name, body, **fields):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}.md"
    path.write_bytes(("---\n" + yaml.safe_dump(fields, allow_unicode=True) + "---\n" + body).encode("utf-8"))
    return path


def accepted_inputs(home):
    return [event["data"]["input_facts"]
            for path in (home / "sessions").rglob("*.jsonl")
            for line in path.read_text(encoding="utf-8").splitlines()
            if (event := json.loads(line)).get("type") == "user/message"
            and event["data"].get("input_facts")]


def command_updates(probe, session_id):
    return [note["params"]["update"] for note in probe._updates.notifications
            if note.get("method") == "session/update"
            and note["params"]["sessionId"] == session_id
            and note["params"]["update"]["sessionUpdate"] == "available_commands_update"]


async def test_acp_advertises_only_invocable_custom_commands(terminal_process, tmp_path):
    case = terminal_process
    home, workspace = case["home"], case["workspace"]
    commands = workspace / ".box-agent/commands"
    write_command(home / "commands", "fixture-task", "User definition must be overridden.",
                  description="Overridden user description")
    valid = write_command(commands, "fixture-task", "ACP_COMMAND_BODY\n$ARGUMENTS",
                          description="项目任务说明", **{"argument-hint": "[目标] --literal",
                          "allowed-tools": [], "model": "fixture-model"})
    for name in ("help", "q", "clash-skill"):
        write_command(commands, name, "A conflicting command must never be advertised.", description=name)
    write_command(commands, "unavailable-task", "An unauthorized model must never be advertised.",
                  model="unavailable-fixture-model")
    skills = home / "fixture-skills"
    skill = skills / "clash-skill/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(b"---\nname: clash-skill\ndescription: A fictional local Skill\n---\nFixture instructions.\n")
    config = yaml.safe_load(case["config"].read_text(encoding="utf-8"))
    config["tools"].update(enable_skills=True, skills_dir=str(skills))
    config["agent"].update(goal_autopilot_enabled=False, memory_maintainer_enabled=False,
                            memory_promotion_proposal_enabled=False)
    (home / "config").mkdir(exist_ok=True)
    (home / "config/config.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    environment = case["env"] | {"BOX_AGENT_BUILTIN_SKILLS_DIR": str(skills), "PYTHONUTF8": "1",
                                 "BOX_AGENT_LOG_FILE": str(home / "log/box-agent.log")}
    probe = AcpHostProbe(command=default_acp_command(), cwd=tmp_path, env=environment, timeout_s=25)
    await probe.start()
    try:
        await probe.initialize()
        session_id = await probe.session_new(cwd=str(workspace), meta={"session_id": "command-catalog-fixture"})
        loaded = await probe.ext_request("list_skills")
        assert "clash-skill" in {item["name"] for item in loaded["skills"]}
        catalog, = command_updates(probe, session_id)
        assert [item["name"] for item in catalog["availableCommands"]] == ["fixture-task"], catalog
        command, = catalog["availableCommands"]
        assert command["name"] == "fixture-task"
        assert command["description"] == "项目任务说明"
        assert command["input"] == {"hint": "[目标] --literal"}
        assert command["_meta"]["source"] == {"scope": "project", "path": str(valid.resolve())}
        assert command["_meta"]["revision"] == sha256(valid.read_bytes()).hexdigest()
        assert {(item["name"], item["code"]) for item in catalog["_meta"]["diagnostics"]} == {
            ("help", "COMMAND_NAME_CONFLICT"), ("q", "COMMAND_NAME_CONFLICT"),
            ("clash-skill", "COMMAND_NAME_CONFLICT"), ("unavailable-task", "COMMAND_MODEL_UNAVAILABLE"),
        }
        assert case["requests"] == []
        with pytest.raises(RpcError) as conflict:
            await probe.session_prompt(session_id, "/clash-skill ambiguous invocation",
                                       meta={"turn_id": "conflicting-command-turn"})
        assert "COMMAND_NAME_CONFLICT" in str(conflict.value) + json.dumps(conflict.value.data)
        assert case["requests"] == []
        response = await probe.session_prompt(session_id, "/fixture-task advertised argument",
                                               meta={"turn_id": "advertised-command-turn"})
        assert response["stopReason"] == "end_turn"
        request, = case["requests"]
        assert request["model"] == "fixture-model" and not request.get("tools")
        assert any(message["role"] == "user" and "ACP_COMMAND_BODY\nadvertised argument" in str(message["content"])
                   for message in request["messages"])
        assert len(command_updates(probe, session_id)) == 1
        assert not probe._protocol.parse_errors
        await probe.request("session/close", {"sessionId": session_id})
        probe._proc.stdin.close()
        assert await asyncio.wait_for(probe._proc.wait(), 5) == 0, probe.stderr_text
    finally:
        await probe.stop()


@pytest.mark.parametrize("transport", ["headless", "stream-json"])
def test_cli_command_keeps_literal_arguments_and_restores_next_turn(terminal_process, transport):
    case = terminal_process
    config = yaml.safe_load(case["config"].read_text(encoding="utf-8"))
    config["tools"]["enable_file_tools"] = True
    config["agent"]["tool_interface_version"] = 2
    case["config"].write_text(yaml.safe_dump(config), encoding="utf-8")
    original_config = case["config"].read_bytes()
    body = "COMMAND_START\n$ARGUMENTS\nCOMMAND_REPEAT\n$ARGUMENTS\nCOMMAND_END\n"
    definition = write_command(case["workspace"] / ".box-agent/commands", "literal-fixture", body,
                               description="Preserve literal parameters", model="fixture-model",
                               **{"allowed-tools": []})
    arguments = ' "quoted words"\t中文 $ARGUMENTS $(echo KEEP_LITERAL) `echo KEEP_LITERAL`  \nsecond line  \n'
    separator = " " if transport == "headless" else "\r\n"
    raw = "/literal-fixture" + separator + arguments
    ordinary = "ORDINARY_NEXT_TURN_WITH_DEFAULT_TOOLS"
    session_id = "literal-command-" + transport
    if transport == "headless":
        first = case["run"]("--session-id", session_id, "--agent", "original",
                            "-p", raw, "--output-format", "json", input="")
        assert first.returncode == 0, first.stderr
        assert json.loads(first.stdout)["session_id"] == session_id
        second = case["run"]("--resume", session_id, "-p", ordinary, "--output-format", "json", input="")
        assert second.returncode == 0, second.stderr
        assert json.loads(second.stdout)["session_id"] == session_id
    else:
        lines = [json.dumps({"type": "user", "message": {"role": "user", "content": text}}, ensure_ascii=False)
                 for text in (raw, ordinary)]
        result = case["run"]("--session-id", session_id, "--agent", "original", "-p",
                             "--input-format", "stream-json", "--output-format", "stream-json",
                             input="\n".join(lines) + "\n")
        assert result.returncode == 0, result.stderr
        output = [json.loads(line) for line in result.stdout.splitlines()]
        assert len([item for item in output if item["type"] == "system"]) == 1
        completed = [item for item in output if item["type"] == "result"]
        assert len(completed) == 2
        assert all(item["session_id"] == session_id and item["exit_code"] == 0 for item in completed)
    command_request, ordinary_request = case["requests"]
    assert command_request["model"] == ordinary_request["model"] == "fixture-model"
    assert not command_request.get("tools")
    assert {item["function"]["name"] for item in ordinary_request["tools"]} >= {"tool_search", "call_tool"}
    expected = body.replace("$ARGUMENTS", arguments)
    assert any(message["role"] == "user" and expected in str(message["content"])
               for message in command_request["messages"])
    inputs = accepted_inputs(case["home"])
    assert len(inputs) == 2
    command_input, = [record for record in inputs if "commandInvocation" in record]
    ordinary_input, = [record for record in inputs if "commandInvocation" not in record]
    invocation = command_input["commandInvocation"]
    assert invocation["model"] == "fixture-model" and invocation["allowedTools"] == []
    assert invocation["revision"] == sha256(definition.read_bytes()).hexdigest()
    assert invocation["originalInput"]["blocks"] == [{"type": "text", "text": raw}]
    assert command_input["fingerprint"] == invocation["originalFingerprint"] == UserInput.text(raw).fingerprint()
    assert invocation["expandedInput"]["blocks"] == command_input["blocks"] == [{"type": "text", "text": expected}]
    assert ordinary_input["blocks"] == [{"type": "text", "text": ordinary}]
    assert case["config"].read_bytes() == original_config
