"""Exercise project controls through the production ACP stdio entry point."""

import asyncio
import json
from pathlib import Path

import pytest
import yaml

from tests.acp_host.probe import AcpHostProbe, RpcError, default_acp_command
from tests.test_command_hooks import command_script, definition


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


async def test_project_controls_and_hooks_use_real_acp_stdio_and_session_scope(tmp_path):
    home = tmp_path / "profile"
    first_work, peer_work = tmp_path / "first workspace", tmp_path / "peer workspace"
    for path in (home / "config", first_work, peer_work):
        path.mkdir(parents=True)
    marker = tmp_path / "hook-events.jsonl"
    command = command_script(tmp_path,
        "import json,sys\nfrom pathlib import Path\n"
        "event=json.loads(sys.stdin.buffer.read())\n"
        f"with Path({str(marker)!r}).open('a', encoding='utf-8') as stream:\n"
        "    stream.write(json.dumps(event, ensure_ascii=False)+'\\n')\n"
        "if event['event'] in {'SessionStart','SessionEnd'}:\n"
        "    print('PROJECT_HOOK_STDOUT_SENTINEL', flush=True)\n"
        "if event['event']=='UserPromptSubmit':\n"
        "    sys.stderr.write('FIXTURE_INPUT_BLOCKED')\n"
        "    raise SystemExit(2)\n"
        "if event['event']=='SessionEnd':\n"
        "    raise SystemExit(3)\n",
        "lifecycle hook")
    _write_json(home / "settings.json", {"hooks": {
        **definition("SessionStart", command), **definition("SessionEnd", command),
    }})
    project = {"permissions": {"allow": ["Read"]}, "hooks": definition("UserPromptSubmit", command)}
    for workspace in (first_work, peer_work):
        _write_json(workspace / ".box-agent/settings.json", project)
    first_source, peer_source = first_work / "AGENTS.md", peer_work / "AGENTS.md"
    first_source.write_bytes(b"Original first-workspace instruction.\n")
    peer_source.write_bytes(b"Independent peer-workspace instruction.\n")
    (home / "config/config.yaml").write_text(yaml.safe_dump({
        "provider": "openai", "api_key": "synthetic-project-services-fixture-key",
        "api_base": "http://127.0.0.1:1/v1", "model": "fixture-never-called",
        "context_window": 32768, "max_output_tokens": 1024, "timeout": 1,
        "retry": {"enabled": False},
        "agent": {"enable_memory": False, "enable_memory_extraction": False,
                  "memory_maintainer_enabled": False, "memory_promotion_proposal_enabled": False},
        "tools": {"enable_mcp": False, "enable_skills": False, "enable_sub_agent": False,
                  "enable_bash": False, "enable_file_tools": False, "enable_todo": False,
                  "enable_plan": False},
    }), encoding="utf-8")
    probe = AcpHostProbe(command=default_acp_command(), cwd=tmp_path,
        env={"BOX_AGENT_HOME": str(home), "BOX_AGENT_LOG_FILE": str(home / "log/box-agent.log"),
             "PYTHONUTF8": "1"}, timeout_s=20)
    await probe.start()

    async def call(method, session, **fields):
        return await probe.ext_request(method, {"sessionId": session, **fields})

    try:
        initialized = await probe.initialize()
        assert initialized["agentInfo"]["name"] == "box-agent"
        first = await probe.session_new(cwd=str(first_work), meta={"session_id": "project-services-first"})
        peer = await probe.session_new(cwd=str(peer_work), meta={"session_id": "project-services-peer"})
        assert first != peer

        with pytest.raises(RpcError) as missing_session:
            await probe.ext_request("permissions/rules", {})
        assert missing_session.value.code == -32602

        rules = await call("permissions/rules", first)
        entry, = [item for item in rules["entries"] if item["scope"] == "project"]
        assert entry["rule"] == "Read" and not entry["approved"] and not entry["active"]
        approved = await call("permissions/rules", first, action="approve", entryId=entry["id"],
                              expectedFingerprint=entry["fingerprint"])
        assert approved["generation"] == rules["generation"] + 1
        assert next(item for item in approved["entries"] if item["id"] == entry["id"])["active"]
        peer_rules = await call("permissions/rules", peer)
        assert len(peer_rules["entries"]) == 1 and not peer_rules["entries"][0]["approved"]

        project["permissions"]["allow"].append("Write")
        _write_json(first_work / ".box-agent/settings.json", project)
        reloaded_rules = await call("permissions/rules", first, action="reload")
        assert reloaded_rules["generation"] == approved["generation"] + 1
        assert {item["rule"]: item["active"] for item in reloaded_rules["entries"]} == {"Read": True, "Write": False}
        assert len((await call("permissions/rules", peer))["entries"]) == 1

        hooks = await call("hooks/commands", first)
        hook, = [item for item in hooks["entries"] if item["scope"] == "project"]
        assert hook["event"] == "UserPromptSubmit" and not hook["approved"]
        approved_hooks = await call("hooks/commands", first, action="approve", entryId=hook["id"],
                                    expectedFingerprint=hook["fingerprint"])
        assert approved_hooks["generation"] == hooks["generation"] + 1
        assert next(item for item in approved_hooks["entries"] if item["id"] == hook["id"])["active"]
        assert not next(item for item in (await call("hooks/commands", peer))["entries"]
                        if item["scope"] == "project")["approved"]
        project["hooks"].update(definition("Notification", command))
        _write_json(first_work / ".box-agent/settings.json", project)
        assert not any(item["event"] == "Notification" for item in (await call("hooks/commands", first))["entries"])
        reloaded_hooks = await call("hooks/commands", first, action="reload")
        assert reloaded_hooks["generation"] == approved_hooks["generation"] + 1
        assert next(item for item in reloaded_hooks["entries"] if item["id"] == hook["id"])["active"]
        assert not next(item for item in reloaded_hooks["entries"] if item["event"] == "Notification")["active"]

        sources = await call("project/instructions/list", first)
        source = next(item for item in sources["sources"] if Path(item["path"]).resolve() == first_source.resolve())
        original = await call("project/instructions/read", first, id=source["id"])
        assert original["content"] == "Original first-workspace instruction.\n" and original["revision"]
        updated = await call("project/instructions/write", first, id=source["id"],
                             content="Updated first-workspace instruction.\n", expectedRevision=original["revision"])
        assert updated["revision"] != original["revision"]
        with pytest.raises(RpcError) as stale:
            await call("project/instructions/write", first, id=source["id"],
                       content="Stale write must not replace content.\n", expectedRevision=original["revision"])
        assert stale.value.code == -32000 and stale.value.data["code"] == "PROJECT_INSTRUCTION_CONFLICT"
        current = await call("project/instructions/read", first, id=source["id"])
        assert current["content"] == first_source.read_text(encoding="utf-8") == "Updated first-workspace instruction.\n"
        assert peer_source.read_text(encoding="utf-8") == "Independent peer-workspace instruction.\n"
        with pytest.raises(RpcError) as wrong_scope:
            await call("project/instructions/read", peer, id=source["id"])
        assert wrong_scope.value.code == -32602
        assert wrong_scope.value.data["code"] == "PROJECT_INSTRUCTION_UNKNOWN_SOURCE"

        with pytest.raises(RpcError) as blocked:
            await probe.session_prompt(first, "不要调用模型：仅验证输入前置门。", meta={"turn_id": "blocked-project-hook"})
        assert blocked.value.code == -32000 and blocked.value.data["code"] == "HOOK_DENIED"
        assert (await call("hooks/commands", first))["generation"] == reloaded_hooks["generation"]
        assert await probe.request("session/close", {"sessionId": first}) == {}
        assert (await call("permissions/rules", peer))["entries"] == peer_rules["entries"]
        assert await probe.request("session/close", {"sessionId": peer}) == {}
        loaded = await probe.request("session/load", {
            "sessionId": first, "cwd": str(first_work), "mcpServers": [],
        })
        assert loaded["_meta"]["replayed"] is True
        assert await probe.request("session/close", {"sessionId": first}) == {}

        events = [json.loads(line) for line in marker.read_text(encoding="utf-8").splitlines()]
        assert [event["event"] for event in events] == [
            "SessionStart", "SessionStart", "UserPromptSubmit", "SessionEnd", "SessionEnd",
            "SessionStart", "SessionEnd",
        ]
        assert events[-2]["payload"]["reason"] == "resume"
        assert events[2]["payload"]["inputId"] == "blocked-project-hook"
        assert events[2]["payload"]["inputFingerprint"]
        assert all(event["runId"] == "" for event in events)
        for workspace in (first_work, peer_work):
            matching = [event for event in events if Path(event["workspace"]).resolve() == workspace.resolve()]
            assert len({event["sessionId"] for event in matching}) == 1
            assert matching[0]["payload"]["reason"] == "startup"
            assert matching[-1]["payload"]["reason"] == "close"
        assert events[2]["payload"]["text"] == "不要调用模型：仅验证输入前置门。"
        assert not probe._protocol.parse_errors
        stdout = (probe._protocol.attempt_dir / "acp-stdout.raw").read_bytes()
        assert b"PROJECT_HOOK_STDOUT_SENTINEL" not in stdout
        logs = list((home / "sessions").rglob("*.jsonl"))
        assert logs
        assert not any(json.loads(line).get("type") == "request/header" for path in logs
                       for line in path.read_text(encoding="utf-8").splitlines())
        probe._proc.stdin.close()
        assert await asyncio.wait_for(probe._proc.wait(), 5) == 0, probe.stderr_text
    finally:
        await probe.stop()
