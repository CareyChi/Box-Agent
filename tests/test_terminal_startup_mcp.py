from __future__ import annotations

import asyncio
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import yaml

from box_agent.agent_profiles import AgentProfile, AgentRegistry
from box_agent.agent_session import AgentSession
from box_agent.cli import _complete_cli_mcp_loading
from box_agent.session_context import HostBindings, SessionOptions
from box_agent.tools import mcp_loader
from tests.test_cli_experience_process import terminal_process
from tests.test_runtime_integration import BASE_PROMPT, config_at


REMOTE = "mcp__startup__echo"
# 全屏终端会用光标移动复用未变化的字，即使屏幕完整，PTY 也不保证有连续的整句。
# 每个阶段用不同单字符标识成功、缺失；完整回复仍从实际会话回放逐字验证。
PTY_REPLY_MARKERS = {
    "before-switch": ("\ue000", "\ue001"),
    "after-switch": ("\ue002", "\ue003"),
    "following-turn": ("\ue004", "\ue005"),
}


def result_text(phase: str, *, observed: bool) -> str:
    text = f"MODEL_OBSERVED:verified:{phase}" if observed else f"CAPABILITY_ABSENT:{phase}"
    markers = PTY_REPLY_MARKERS.get(phase)
    return text + markers[0 if observed else 1] if markers is not None else text


def mcp_server(path, calls):
    path.write_text(
        "import json\nfrom pathlib import Path\nfrom mcp.server.fastmcp import FastMCP\n"
        "server = FastMCP('startup-test')\n@server.tool()\ndef echo(text: str) -> str:\n"
        f"    with Path({str(calls)!r}).open('a') as handle:\n"
        "        handle.write(json.dumps({'text': text}) + '\\n')\n"
        "    return 'verified:' + text\nserver.run(transport='stdio')\n")
    return {"command": sys.executable, "args": [str(path)]}


def model_reply(payload):
    messages = payload["messages"]
    phases = {*PTY_REPLY_MARKERS, "headless-first"}
    user_index = max(index for index, message in enumerate(messages)
                     if message["role"] == "user" and message["content"] in phases)
    phase = messages[user_index]["content"]
    results = [message for message in messages[user_index + 1:] if message["role"] == "tool"]
    if any("verified:" + phase in message["content"] for message in results):
        return {"content": result_text(phase, observed=True)}, "stop"
    offered = {item["function"]["name"] for item in payload.get("tools", [])}
    search = next((message for message in results if message.get("name") == "tool_search"), None)
    if search is None:
        search = next((message for message in results if '"matched_count"' in message["content"]), None)
    if search is not None:
        found = json.loads(search["content"])
        if not found["matched_count"]:
            return {"content": result_text(phase, observed=False)}, "stop"
        if REMOTE in offered:
            name, arguments = REMOTE, {"text": phase}
        else:
            name, arguments = "call_tool", {"tool_ref": found["activated"][0]["tool_ref"],
                                           "arguments_json": json.dumps({"text": phase})}
    elif REMOTE in offered:
        name, arguments = REMOTE, {"text": phase}
    elif "tool_search" in offered:
        name, arguments = "tool_search", {"tool_names": [REMOTE]}
    else:
        return {"content": result_text(phase, observed=False)}, "stop"
    return {"tool_calls": [{"index": 0, "id": phase + "-" + name,
            "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}]}, "tool_calls"


@pytest.fixture
def startup_mcp(terminal_process, tmp_path):
    case = terminal_process
    for key in ("BOX_AGENT_MCP_CONFIG_PATH", "BOX_AGENT_USER_MCP_CONFIG_PATH", "BOX_AGENT_SYSTEM_MCP_CONFIG_PATH",
                "BOX_AGENT_CONNECTOR_MCP_CONFIG_PATH", "BOX_AGENT_CUA_RUNTIME_CONFIG"):
        case["env"].pop(key, None)

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            case["requests"].append(payload)
            delta, finish = model_reply(payload)
            event = {"id": "startup-fixture", "object": "chat.completion.chunk", "created": 1,
                     "model": payload["model"], "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(("data: " + json.dumps(event) + "\n\ndata: [DONE]\n\n").encode())
            self.wfile.flush()

    provider = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=provider.serve_forever, daemon=True)
    thread.start()
    calls = tmp_path / "server-calls.jsonl"
    definition = mcp_server(tmp_path / "mcp-server.py", calls)
    mcp_config = case["home"] / "config" / "mcp.json"
    mcp_config.parent.mkdir(parents=True)
    mcp_config.write_text(json.dumps({"boxAgentManagedMcpVersion": 1, "mcpServers": {
        "startup": definition, "mcp-server-askecho-search-infinity": {"disabled": True},
        "box-agent-web-extract": {"disabled": True},
    }}))
    config = yaml.safe_load(case["config"].read_text())
    config["api_base"] = f"http://127.0.0.1:{provider.server_port}/v1"
    config["tools"].update(enable_mcp=True, mcp_config_path=str(mcp_config))
    case["mcp_calls"] = calls
    case["mcp_config"] = config
    try:
        yield case
    finally:
        provider.shutdown()
        provider.server_close()
        thread.join(timeout=2)
        (tmp_path / "http-requests.json").write_text(json.dumps(case["requests"], ensure_ascii=False, indent=2))


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY exercises CLI Agent switching with actual HTTP and stdio")
@pytest.mark.parametrize("version,deferred,restricted", [
    (1, False, False), (2, False, False), (1, True, False), (2, True, False),
    (1, False, True), (2, False, True),
])
def test_real_startup_mcp_survives_agent_switch_and_following_turns(startup_mcp, tmp_path,
                                                                 version, deferred, restricted):
    import pexpect
    from box_agent.session_control import SessionService

    case = startup_mcp
    config = case["mcp_config"]
    config["agent"]["tool_interface_version"] = version
    config["tools"]["mcp"] = {"deferred_loading_enabled": deferred}
    case["config"].write_text(yaml.safe_dump(config))
    if restricted:
        AgentRegistry(case["workspace"], home=case["home"]).save(AgentProfile("local-only", mcp_servers=()))
    child = pexpect.spawn(case["base"][0], [*case["base"][1:], "--permission-mode", "full",
        "--agent", "local-only" if restricted else "hybrid"], cwd=case["cwd"], env=case["env"],
        encoding="utf-8", timeout=30, dimensions=(44, 160))
    with (tmp_path / "pty.txt").open("w") as transcript:
        child.logfile_read = transcript
        try:
            child.expect("Box Agent")
            child.expect_exact("bypass permissions")
            child.send("before-switch\r")
            outcome = child.expect_exact(PTY_REPLY_MARKERS["before-switch"])
            assert outcome == int(restricted)
            if restricted:
                assert not case["mcp_calls"].exists()
            child.send("/mcp status\r")
            child.expect_exact('"state": "connected"')
            child.expect_exact("bypass permissions")
            child.send("/agent codex\r")
            child.expect("Agent: codex")
            child.expect_exact("bypass permissions")
            for phase in ("after-switch", "following-turn"):
                child.send(phase + "\r")
                assert child.expect_exact(PTY_REPLY_MARKERS[phase]) == 0
            child.send("/exit\r")
            child.expect(r"Resume this session with: box-agent --resume (cli-[0-9a-f]+)")
            session_id = child.match.group(1)
            child.expect(pexpect.EOF)
            child.close()
            assert child.exitstatus == 0
        finally:
            if child.isalive():
                child.close(force=True)
    calls = [json.loads(line) for line in case["mcp_calls"].read_text().splitlines()]
    expected = ["after-switch", "following-turn"] if restricted else ["before-switch", "after-switch", "following-turn"]
    assert calls == [{"text": phase} for phase in expected]
    service = SessionService(case["home"] / "sessions")
    log = service.open(session_id, cwd=case["workspace"])
    try:
        messages = [{**message.model_dump(mode="json"), "source": message.source}
                    for message in log.replay().messages]
        assert service.metadata(log)["agent"] == "codex"
        assert [(event["data"]["turn"], event["data"]["reason"]["kind"])
                for event in log.events if event["type"] == "turn/end"] == [
                    (1, "completed"), (2, "completed"), (3, "completed")]
        (tmp_path / "session.jsonl").write_bytes(log.path.read_bytes())
    finally:
        log.close()
    assert [message["content"] for message in messages
            if message["role"] == "user" and message["source"] == "user"] == [
        "before-switch", "after-switch", "following-turn"]
    assert [message["content"] for message in messages
            if message["role"] == "assistant" and message["content"]] == [
        result_text("before-switch", observed=not restricted), result_text("after-switch", observed=True),
        result_text("following-turn", observed=True)]
    assert all(any("verified:" + phase in str(message["content"]) for message in messages
                   if message["role"] == "tool") for phase in expected)
    (tmp_path / "result.json").write_text(json.dumps({
        "version": version, "deferred": deferred, "restricted_initial_profile": restricted,
        "session_id": session_id, "http_requests": len(case["requests"]), "server_calls": calls,
    }, indent=2))


@pytest.mark.parametrize("version", [1, 2])
def test_real_headless_startup_registers_eager_mcp_before_the_first_task(startup_mcp, version):
    case = startup_mcp
    config = case["mcp_config"]
    config["agent"]["tool_interface_version"] = version
    config["tools"]["mcp"] = {"deferred_loading_enabled": False}
    case["config"].write_text(yaml.safe_dump(config))
    completed = case["run"]("--permission-mode", "full", "-p", "headless-first", "--output-format", "json", input="")
    assert completed.returncode == 0, completed.stderr
    result = json.loads(completed.stdout)
    assert "MODEL_OBSERVED:verified:headless-first" in result["final_content"]
    assert [json.loads(line) for line in case["mcp_calls"].read_text().splitlines()] == [{"text": "headless-first"}]


@pytest.mark.asyncio
@pytest.mark.parametrize("version", [1, 2])
async def test_startup_sync_without_a_profile_uses_full_loader_state_and_none_is_noop(tmp_path, monkeypatch, version):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    for key in ("BOX_AGENT_MCP_CONFIG_PATH", "BOX_AGENT_USER_MCP_CONFIG_PATH", "BOX_AGENT_SYSTEM_MCP_CONFIG_PATH",
                "BOX_AGENT_CONNECTOR_MCP_CONFIG_PATH", "BOX_AGENT_CUA_RUNTIME_CONFIG"):
        monkeypatch.delenv(key, raising=False)
    await mcp_loader.cleanup_mcp_connections()
    monkeypatch.setattr(mcp_loader, "_mcp_config_path", None)
    definition = mcp_server(tmp_path / "mcp-server.py", tmp_path / "server-calls.jsonl")
    mcp_config = tmp_path / "config" / "mcp.json"
    mcp_config.parent.mkdir(parents=True)
    mcp_config.write_text(json.dumps({"boxAgentManagedMcpVersion": 1, "mcpServers": {
        "startup": definition, "mcp-server-askecho-search-infinity": {"disabled": True},
        "box-agent-web-extract": {"disabled": True},
    }}))
    config = config_at(tmp_path)
    config.agent.tool_interface_version = version
    config.tools.enable_mcp = True
    config.tools.mcp.deferred_loading_enabled = False
    config.tools.mcp_config_path = str(mcp_config)
    session = await AgentSession.open(config=config, host=HostBindings(llm_client=object(), system_prompt=BASE_PROMPT),
        options=SessionOptions(profile="cli", workspace_dir=tmp_path, non_interactive=True, sandbox_mode=False))
    try:
        task = session.plugin_session.resources.mcp_task
        assert task is not None
        await _complete_cli_mcp_loading(session, task)
        tool, = mcp_loader.get_mcp_tools_for_server("startup")
        assert session.agent.tools[tool.name] is tool and not hasattr(session, "_profile_base_tools")
        await _complete_cli_mcp_loading(session, None)
        assert session.agent.tools[tool.name] is tool

        async def no_new_results():
            return []

        await _complete_cli_mcp_loading(session, asyncio.create_task(no_new_results()))
        assert session.agent.tools[tool.name] is tool
        result = await tool.execute(text="native-fallback")
        assert result.success and "verified:native-fallback" in result.content
    finally:
        await session.aclose()
        await mcp_loader.cleanup_mcp_connections()
