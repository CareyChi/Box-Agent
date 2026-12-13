"""Scoped MCP management and frozen resources through the production entry points."""

import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import textwrap

import pytest
import yaml

from box_agent.api.input import UserInput
from tests.acp_host.probe import AcpHostProbe, RpcError, default_acp_command
from tests.test_cli_experience_process import terminal_process


ROOT = Path(__file__).resolve().parents[1]


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def records(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def accepted_inputs(home, input_id):
    return [(path, event["data"]["input_facts"]) for path in (home / "sessions").rglob("*.jsonl")
            for event in records(path) if event.get("type") == "user/message"
            and (event["data"].get("input_facts") or {}).get("id") == input_id]


def resource_server(tmp_path):
    script = tmp_path / "resource-only fixture.py"
    script.write_text(textwrap.dedent('''\
        import asyncio
        import json
        import os
        from pathlib import Path
        import sys
        from mcp import types
        from mcp.server.lowlevel import Server
        from mcp.server.lowlevel.helper_types import ReadResourceContents
        from mcp.server.stdio import stdio_server

        marker, source = map(Path, sys.argv[1:3])
        server = Server("ordinary-resource-fixture")

        def record(event, **fields):
            with marker.open("a", encoding="utf-8", newline="\\n") as stream:
                stream.write(json.dumps({"event": event, "pid": os.getpid(), **fields}) + "\\n")

        @server.list_resources()
        async def list_resources():
            return [types.Resource(uri="fixture://text", name="text", mimeType="text/plain"),
                    types.Resource(uri="fixture://blob", name="blob", mimeType="application/octet-stream")]

        @server.read_resource()
        async def read_resource(uri):
            record("read", uri=str(uri))
            if str(uri) == "fixture://text":
                return [ReadResourceContents(source.read_text(encoding="utf-8"), "text/plain")]
            if str(uri) == "fixture://blob":
                return [ReadResourceContents(b"\\x00\\xffowned ordinary MCP blob", "application/octet-stream")]
            raise ValueError("fixture resource does not exist")

        async def main():
            record("start", owner=os.environ["MCP_FIXTURE_OWNER"])
            try:
                async with stdio_server() as (reader, writer):
                    await server.run(reader, writer, server.create_initialization_options())
            finally:
                record("close")

        asyncio.run(main())
        '''), encoding="utf-8")
    return script


async def test_offline_mcp_cli_preserves_scopes_and_never_starts_server_or_model(tmp_path):
    home, workspace = tmp_path / "offline-profile", tmp_path / "offline-workspace"
    workspace.mkdir()
    marker = tmp_path / "must-not-start"
    server = {"command": sys.executable, "args": ["-c", f"from pathlib import Path; Path({str(marker)!r}).touch()"],
              "env": {"FIXTURE_LITERAL": "synthetic-offline-private-value",
                      "FIXTURE_REFERENCE": "${UNSET_OFFLINE_MCP_VALUE}"}}
    original = {"mcpServers": {"preserved": {"command": sys.executable, "disabled": True}},
                "x-fixture-extension": {"keep": [1, 2]}}
    write_json(workspace / ".mcp.json", original)
    supplied = tmp_path / "server config.json"
    write_json(supplied, server)
    env = os.environ | {"BOX_AGENT_HOME": str(home), "PYTHONPATH": str(ROOT), "PYTHONUTF8": "1"}

    async def cli(*arguments, expected=0):
        process = await asyncio.create_subprocess_exec(sys.executable, "-m", "box_agent.cli",
            "--workspace", str(workspace), "mcp", *arguments, cwd=tmp_path, env=env,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), 20)
        except BaseException:
            if process.returncode is None:
                process.kill()
            await process.wait()
            raise
        assert process.returncode == expected, stderr.decode("utf-8", errors="replace")
        assert b"synthetic-offline-private-value" not in stdout
        return json.loads(stdout) if expected == 0 else stderr.decode("utf-8")

    added = await cli("add", "docs", "@" + str(supplied), "--scope", "project")
    assert added["saved"] and not added["connected"] and added["scope"] == "project"
    listing = await cli("list", "--scope", "project")
    assert [row["name"] for row in listing["servers"]] == ["docs", "preserved"]
    shown = await cli("get", "docs", "--scope", "project")
    assert shown["config"]["env"] == {"FIXTURE_LITERAL": "[redacted]",
                                      "FIXTURE_REFERENCE": "${UNSET_OFFLINE_MCP_VALUE}"}
    assert json.loads((workspace / ".mcp.json").read_text())["mcpServers"]["docs"] == server
    user = await cli("add", "user-only", json.dumps(server))
    assert user["scope"] == "user" and user["saved"] and not user["connected"]
    assert [row["name"] for row in (await cli("list"))["servers"]] == ["user-only"]
    assert await cli("add", "not-json", str(supplied), "--scope", "project", expected=2)
    removed = await cli("remove", "docs", "--scope", "project")
    assert removed["saved"] and not removed["connected"]
    assert json.loads((workspace / ".mcp.json").read_text()) == original
    assert json.loads((home / "config/mcp.json").read_text())["mcpServers"]["user-only"] == server
    assert not (home / "config/config.yaml").exists() and not marker.exists()


async def test_acp_project_mcp_owns_resource_connections_and_replays_frozen_input(terminal_process, tmp_path):
    case = terminal_process
    home, first_work = case["home"], case["workspace"]
    peer_work = tmp_path / "peer workspace"
    peer_work.mkdir()
    script = resource_server(tmp_path)
    first_marker, peer_marker = tmp_path / "first-mcp.jsonl", tmp_path / "peer-mcp.jsonl"
    first_source, peer_source = first_work / "resource.txt", peer_work / "resource.txt"
    first_source.write_text("FIRST_FROZEN_RESOURCE 正文", encoding="utf-8")
    peer_source.write_text("PEER_INDEPENDENT_RESOURCE", encoding="utf-8")
    command_path = first_work / ".box-agent/commands/resource-fixture.md"
    command_path.parent.mkdir(parents=True)
    command_path.write_text("---\ndescription: Attach an ordinary MCP resource\n---\nFROZEN_COMMAND_BODY\n$ARGUMENTS", encoding="utf-8")

    def configuration(marker, source, owner):
        return {"command": sys.executable, "args": [str(script), str(marker), str(source)],
                "env": {"MCP_FIXTURE_OWNER": "${" + owner + "}", "PRIVATE_TOKEN": "synthetic-process-private-value"},
                "connect_timeout": 10, "execute_timeout": 10}

    first_config = configuration(first_marker, first_source, "MCP_FIRST_OWNER")
    peer_config = configuration(peer_marker, peer_source, "MCP_PEER_OWNER")
    write_json(first_work / ".mcp.json", {"mcpServers": {"docs": first_config}, "x-fixture-extension": "preserved"})
    write_json(peer_work / ".mcp.json", {"mcpServers": {"docs": peer_config}})
    config = yaml.safe_load(case["config"].read_text(encoding="utf-8"))
    config["agent"].update(goal_autopilot_enabled=False, memory_maintainer_enabled=False,
                            memory_promotion_proposal_enabled=False)
    (home / "config").mkdir(exist_ok=True)
    (home / "config/config.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    environment = case["env"] | {"MCP_FIRST_OWNER": "first-workspace", "MCP_PEER_OWNER": "peer-workspace",
                                 "BOX_AGENT_LOG_FILE": str(home / "log/box-agent.log")}
    probe = AcpHostProbe(command=default_acp_command(), cwd=tmp_path, env=environment, timeout_s=25)
    await probe.start()

    async def call(method, session, **arguments):
        return await probe.ext_request(method, {"sessionId": session, **arguments})

    async def project(session):
        return await call("mcp/project", session)

    raw = "/resource-fixture @docs:fixture://text @docs:fixture://text @docs:fixture://blob"
    first_turn = {"turn_id": "frozen-resource-turn"}
    blob = b"\x00\xffowned ordinary MCP blob"
    try:
        assert (await probe.initialize())["agentInfo"]["name"] == "box-agent"
        first = await probe.session_new(cwd=str(first_work), meta={"session_id": "mcp-owner-first"})
        peer = await probe.session_new(cwd=str(peer_work), meta={"session_id": "mcp-owner-peer"})
        for session in (first, peer):
            entry, = (await project(session))["servers"]
            assert entry["name"] == "docs" and entry["state"] == "pending" and not entry["approved"]
        assert not first_marker.exists() and not peer_marker.exists() and not case["requests"]
        with pytest.raises(RpcError) as missing:
            await probe.ext_request("mcp/project", {})
        assert missing.value.code == -32602
        shown = await call("mcp/config", first, action="get", scope="project", name="docs")
        assert shown["config"]["env"] == {"MCP_FIXTURE_OWNER": "${MCP_FIRST_OWNER}", "PRIVATE_TOKEN": "[redacted]"}
        assert (await call("mcp/config", peer, scope="project"))["servers"][0]["config"]["args"] == peer_config["args"]

        extra = await call("mcp/config", first, action="add", scope="project", name="offline-extra",
                           config={"command": sys.executable, "disabled": True})
        assert extra["saved"] and not extra["connected"]
        assert len((await project(first))["servers"]) == 1
        reloaded = await call("mcp/project", first, action="reload")
        assert {entry["name"] for entry in reloaded["servers"]} == {"docs", "offline-extra"}
        assert len((await project(peer))["servers"]) == 1
        assert (await call("mcp/config", first, action="remove", scope="project", name="offline-extra"))["saved"]
        await call("mcp/project", first, action="reload")
        assert json.loads((first_work / ".mcp.json").read_text())["x-fixture-extension"] == "preserved"
        with pytest.raises(RpcError) as unapproved:
            await probe.session_prompt(first, raw, meta=first_turn)
        assert unapproved.value.code == -32000 and unapproved.value.data["code"] == "MCP_APPROVAL_REQUIRED"
        assert not first_marker.exists() and not peer_marker.exists() and not case["requests"]
        first_entry, = (await project(first))["servers"]
        with pytest.raises(RpcError) as stale:
            await call("mcp/project", first, action="approve", name="docs", expectedFingerprint="0" * 64)
        assert stale.value.code == -32000 and stale.value.data["code"] == "CONFIGURATION_CONFLICT"
        enabled = await call("mcp/project", first, action="approve", name="docs",
                             expectedFingerprint=first_entry["fingerprint"])
        assert enabled["servers"][0]["state"] == "connected", enabled
        assert enabled["servers"][0]["toolCount"] == 0
        assert records(first_marker)[0]["owner"] == "first-workspace" and not peer_marker.exists()
        peer_entry, = (await project(peer))["servers"]
        peer_enabled = await call("mcp/project", peer, action="approve", name="docs",
                                  expectedFingerprint=peer_entry["fingerprint"])
        assert peer_enabled["servers"][0]["state"] == "connected", peer_enabled
        assert peer_enabled["servers"][0]["toolCount"] == 0
        assert records(peer_marker)[0]["owner"] == "peer-workspace"

        assert (await probe.session_prompt(first, raw, meta=first_turn))["stopReason"] == "end_turn"
        first_reads = [event["uri"] for event in records(first_marker) if event["event"] == "read"]
        assert first_reads == ["fixture://text", "fixture://blob"]
        request = json.dumps(case["requests"][-1]["messages"], ensure_ascii=False)
        assert "FIRST_FROZEN_RESOURCE 正文" in request and "FROZEN_COMMAND_BODY" in request
        assert "PEER_INDEPENDENT_RESOURCE" not in request
        (log_path, frozen), = accepted_inputs(home, first_turn["turn_id"])
        assert frozen["fingerprint"] == UserInput.text(raw, input_id=first_turn["turn_id"]).fingerprint()
        assert frozen["commandInvocation"]["name"] == "resource-fixture"
        frozen_blob, = [content for resource in frozen["mcpResources"] for content in resource["contents"]
                        if content["type"] == "blob"]
        assert frozen_blob["sha256"] == sha256(blob).hexdigest()
        blob_path = log_path.parent / frozen_blob["contentRef"]
        assert blob_path.read_bytes() == blob
        assert (await probe.session_prompt(peer, "@docs:fixture://text", meta={"turn_id": "peer-first"}))["stopReason"] == "end_turn"
        peer_request = json.dumps(case["requests"][-1]["messages"], ensure_ascii=False)
        assert "PEER_INDEPENDENT_RESOURCE" in peer_request and "FIRST_FROZEN_RESOURCE" not in peer_request

        first_source.write_text("REMOTE_BODY_CHANGED_AFTER_ACCEPTANCE", encoding="utf-8")
        command_path.write_text("---\nunknown-field: invalid after acceptance\n---\nCHANGED_COMMAND_BODY", encoding="utf-8")
        revoked = await call("mcp/project", first, action="revoke", name="docs",
                             expectedFingerprint=first_entry["fingerprint"])
        assert revoked["servers"][0]["state"] == "pending" and not revoked["servers"][0]["approved"]
        requests_before = len(case["requests"])
        with pytest.raises(RpcError) as duplicate:
            await probe.session_prompt(first, raw, meta=first_turn)
        assert duplicate.value.data["details"] == "TURN_ALREADY_ACCEPTED"
        with pytest.raises(RpcError) as changed:
            await probe.session_prompt(first, raw + " changed", meta=first_turn)
        assert changed.value.data["details"] == "TURN_IDEMPOTENCY_CONFLICT"
        assert len(case["requests"]) == requests_before
        assert [event["uri"] for event in records(first_marker) if event["event"] == "read"] == first_reads
        assert accepted_inputs(home, first_turn["turn_id"]) == [(log_path, frozen)]
        assert await probe.request("session/close", {"sessionId": first}) == {}
        peer_source.write_text("PEER_STILL_CONNECTED_AFTER_FIRST_CLOSE", encoding="utf-8")
        assert (await probe.session_prompt(peer, "@docs:fixture://text", meta={"turn_id": "peer-after-close"}))["stopReason"] == "end_turn"
        assert "PEER_STILL_CONNECTED_AFTER_FIRST_CLOSE" in json.dumps(case["requests"][-1]["messages"])
        assert len([event for event in records(peer_marker) if event["event"] == "start"]) == 1
        assert await probe.request("session/close", {"sessionId": peer}) == {}
        assert not probe._protocol.parse_errors
        probe._proc.stdin.close()
        assert await asyncio.wait_for(probe._proc.wait(), 5) == 0, probe.stderr_text
    finally:
        await probe.stop()

    resumed = AcpHostProbe(command=default_acp_command(), cwd=tmp_path, env=environment, timeout_s=25)
    await resumed.start()
    try:
        await resumed.initialize()
        await resumed.request("session/resume", {"sessionId": first, "cwd": str(first_work), "mcpServers": []})
        with pytest.raises(RpcError) as repeated:
            await resumed.session_prompt(first, raw, meta=first_turn)
        assert repeated.value.data["details"] == "TURN_ALREADY_ACCEPTED"
        assert (await resumed.session_prompt(first, "Continue from the accepted resources.",
                                             meta={"turn_id": "after-resource-resume"}))["stopReason"] == "end_turn"
        restored_request = json.dumps(case["requests"][-1]["messages"], ensure_ascii=False)
        assert "FIRST_FROZEN_RESOURCE 正文" in restored_request and "FROZEN_COMMAND_BODY" in restored_request
        assert "REMOTE_BODY_CHANGED_AFTER_ACCEPTANCE" not in restored_request
        assert "CHANGED_COMMAND_BODY" not in restored_request
        assert blob_path.read_bytes() == blob
        assert len([event for event in records(first_marker) if event["event"] == "start"]) == 1
        assert [event["uri"] for event in records(first_marker) if event["event"] == "read"] == first_reads
        assert await resumed.request("session/close", {"sessionId": first}) == {}
        assert not resumed._protocol.parse_errors
        resumed._proc.stdin.close()
        assert await asyncio.wait_for(resumed._proc.wait(), 5) == 0, resumed.stderr_text
    finally:
        await resumed.stop()
