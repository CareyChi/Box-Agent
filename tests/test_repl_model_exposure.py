"""Browser REPL discovery preserves compatible tools and retired CUA fences."""
import json
from collections import OrderedDict
from types import SimpleNamespace

import pytest

from box_agent.plugins.repl import RunBinding
from box_agent.plugins.repl.runtime import ReplRuntime, Realm
from box_agent.plugins.repl.tools import create_tools
from box_agent.schema import FunctionCall, Message, ToolCall
from box_agent.tools.engine.engine import DefaultToolEngine
from box_agent.tools.mcp_tool_catalog import MCPToolCatalog
from box_agent.tools.mcp_tool_search import MCPToolExposureManager, ToolSearchTool
from box_agent.tools.tool_call_tool import CallTool
from tests.test_local_tool_search import LocalTool
from tests.test_mcp_tool_search import FakeMCPTool


@pytest.fixture(autouse=True)
def legacy_cua_registration(monkeypatch):
    from box_agent.tools import mcp_loader

    # This catalog contains a confirmed old Driver and the registered CUA owner.
    monkeypatch.setattr(mcp_loader, "_retired_cua_servers", {"computer-use"})
    monkeypatch.setattr(mcp_loader, "_cua_service", SimpleNamespace(name="desktop-custom"))


def setup(tmp_path, *, stable=True, deferred=True):
    catalog, active = MCPToolCatalog(), OrderedDict()
    manager = MCPToolExposureManager(catalog, active, deferred_mcp=deferred)
    gui = [FakeMCPTool(name, server, "click GUI", always_load=True) for name, server in [
        ("managed_browser_click", "playwright"), ("user_browser_click", "browser-gateway"),
        ("mcp__computer-use__click", "computer-use"), ("custom_click", "desktop-custom"),
    ]]
    other = FakeMCPTool("crm_lookup", "crm", "lookup", always_load=True)
    for tool in [*gui, other]:
        catalog.replace_server(tool.server_name, [tool])
    read = FakeMCPTool("user_browser_read_current_page", "browser-gateway", "read current browser body", always_load=True)
    catalog.replace_server("browser-gateway", [gui[1], read])
    gui.append(read)
    ready = LocalTool("ensure_cua_ready")
    runtime = ReplRuntime(node="unused", workspace=tmp_path, cua_service=SimpleNamespace(name="desktop-custom"))
    search = ToolSearchTool(catalog, active)
    tools = {tool.name: tool for tool in [search, CallTool(), ready, *create_tools(runtime)]}
    if not deferred:
        tools.update({t.name: t for t in [*gui, other]})
    search._local_tools_provider = lambda: tools.values()
    if stable:
        manager.enable_stable_prefix(search)
    manager._live_candidates = lambda: tools
    agent = SimpleNamespace(tools=tools, messages=[], mcp_tool_exposure=manager)
    engine = DefaultToolEngine(tools=tools, tool_exposure=manager)
    config = SimpleNamespace(plugins={"repl": {"trusted_local_code": True},
                                      "cua": {"server_name": "desktop-custom"}})
    binding = RunBinding(SimpleNamespace(session=SimpleNamespace(config=config), options=SimpleNamespace(current_turn_text="当前页面")))
    return catalog, manager, search, gui, runtime, agent, engine, binding


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["网页截图", "webpage screenshot"])
async def test_managed_viewport_capture_is_discoverable_without_granting_extra_tools(tmp_path, query):
    _, _, search, _, _, agent, engine, binding = setup(tmp_path)
    binding.install_agent(agent)
    try:
        engine.prepare_tools()
        result = json.loads((await search.execute(query=query)).content)
        assert "browser_repl_js" in {tool["name"] for tool in result["activated"]}
    finally:
        binding.close()


@pytest.mark.asyncio
async def test_reset_or_native_repl_alone_does_not_hide_browser_actions(tmp_path):
    _, _, search, gui, _, agent, _, binding = setup(tmp_path)
    del agent.tools["browser_repl_js"]
    binding.install_agent(agent)
    result = await search.execute(tool_names=[gui[0].name, gui[1].name, "ensure_cua_ready"])
    assert {t["name"] for t in json.loads(result.content)["activated"]} == {gui[0].name, gui[1].name}


@pytest.mark.asyncio
@pytest.mark.parametrize("stable", [True, False])
@pytest.mark.parametrize("deferred", [True, False])
async def test_repl_preserves_browser_tools_and_hides_retired_cua_tools(tmp_path, stable, deferred):
    catalog, manager, search, gui, runtime, agent, engine, binding = setup(tmp_path, stable=stable, deferred=deferred)
    gui[0].aliases = ("old_browser_click",)
    binding.install_agent(agent)
    prepared = engine.prepare_tools()
    blocked = {gui[2].name, gui[3].name, "ensure_cua_ready"}
    assert not blocked & {d.name for d in prepared.definitions}
    for query in [dict(tool_names=list(blocked) + ["old_browser_click"]), dict(query="click GUI"),
                  dict(server_name="playwright"), dict(server_name="browser-gateway"),
                  dict(server_name="computer-use"), dict(server_name="desktop-custom")]:
        result = json.loads((await search.execute(**query)).content)
        assert not blocked & {t["name"] for t in result["activated"]}
    result = json.loads((await search.execute(tool_names=["cua_repl_js", "browser_repl_js", "crm_lookup"])).content)
    assert {t["name"] for t in result["activated"]} == {"cua_repl_js", "browser_repl_js", "crm_lookup"}
    assert not blocked & {json.loads(x)["name"] for x in manager.pending_bootstrap_descriptions()}
    # Reconnecting a browser keeps it discoverable under its new generation.
    replacement = FakeMCPTool("managed_browser_click", "playwright", always_load=True)
    catalog.replace_server("playwright", [replacement])
    assert json.loads((await search.execute(tool_names=[replacement.name])).content)["activated"]
    assert manager.is_current_target(replacement.name, replacement)
    assert manager.validate_call(replacement.name, replacement.mcp_generation, replacement) is None
    binding.close()
    assert manager.validate_call(replacement.name, replacement.mcp_generation, replacement) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("index", [2, 3])
async def test_previous_refs_and_direct_readiness_are_rejected_after_repl_binding(tmp_path, index):
    _, manager, search, gui, _, agent, engine, binding = setup(tmp_path)
    engine.prepare_tools()
    result = await search.execute(tool_names=[gui[index].name])
    ref = json.loads(result.content)["activated"][0]["tool_ref"]
    manager.record_search_result("s", result.content)
    manager.acknowledge_search_results([Message(role="tool", name="tool_search", tool_call_id="s", content=result.content)])
    before = engine.prepare_tools()
    call = ToolCall(id="x", type="function", function=FunctionCall(name="call_tool", arguments={"tool_ref": ref, "arguments_json": "{}"}))
    assert before.resolve_call(call)[2] is None
    assert before.validate_call("ensure_cua_ready") is None
    binding.install_agent(agent)
    assert before.resolve_call(call)[2] is not None  # even an already prepared request
    assert before.validate_call("ensure_cua_ready") is not None
    assert engine.prepare_tools().resolve_call(call)[2] is not None
    assert manager.restore_compacted_descriptions([]) == []
    assert gui[index].calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("deferred", [True, False])
async def test_hidden_browser_is_callable_internally_with_existing_policy(tmp_path, deferred):
    import threading
    import time
    from box_agent.tools.base import ToolInvocationContext
    _, _, _, gui, runtime, agent, engine, binding = setup(tmp_path, deferred=deferred)
    binding.install_agent(agent)
    engine.prepare_tools()
    realm = Realm(cell={"cancelled": threading.Event(), "context": ToolInvocationContext(), "receipts": []})
    result, _ = await runtime._invoke(realm, gui[0].name, {}, time.monotonic() + 10, None)
    assert result.success and gui[0].calls == 1
    result, _ = await runtime._invoke(realm, gui[1].name, {}, time.monotonic() + 10, None)
    assert result.success and gui[1].calls == 1
    runtime.turn_text = "写一首诗"
    with pytest.raises(ValueError):
        await runtime._invoke(realm, gui[1].name, {}, time.monotonic() + 10, None)
    assert gui[1].calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("gui_index", "strict"), [(0, True), (1, True), (2, False), (3, False)])
async def test_retired_or_host_disabled_tools_reject_historical_refs_without_repl(tmp_path, gui_index, strict):
    _, manager, search, gui, _, agent, engine, binding = setup(tmp_path)
    agent.require_browser_repl = strict
    binding.run.session.config.plugins.pop("repl")
    for name in list(agent.tools):
        if "_repl_" in name:
            del agent.tools[name]
    engine.prepare_tools()
    old = await search.execute(tool_names=[gui[gui_index].name])
    ref = json.loads(old.content)["activated"][0]["tool_ref"]
    manager.record_search_result("old", old.content)
    manager.acknowledge_search_results([Message(role="tool", name="tool_search", tool_call_id="old", content=old.content)])
    request = ToolCall(id="x", type="function", function=FunctionCall(
        name="call_tool", arguments={"tool_ref": ref, "arguments_json": "{}"}))
    prepared = engine.prepare_tools()
    assert prepared.resolve_call(request)[2] is None
    binding.install_agent(agent)
    assert prepared.resolve_call(request)[2] is not None
    assert engine.prepare_tools().resolve_call(request)[2] is not None
    assert manager.restore_compacted_descriptions([]) == []
    result = await search.execute(tool_names=[t.name for t in gui] + ["browser_repl_js"])
    expected = set() if strict else {t.name for t in gui if t.server_name in {"playwright", "browser-gateway"}}
    assert {t["name"] for t in json.loads(result.content)["activated"]} == expected

    from box_agent.core import run_agent_loop
    from box_agent.events import ToolCallResult
    from tests.test_tool_engine_preparation_integration import ScriptedLLM

    events = [event async for event in run_agent_loop(
        llm=ScriptedLLM(request), tools=agent.tools,
        messages=[Message(role="user", content="继续操作当前页面")],
        tool_exposure_manager=manager, max_steps=2,
    )]
    results = [event for event in events if isinstance(event, ToolCallResult)]
    assert len(results) == 1 and not results[0].success
    assert "tool_ref" in results[0].error
    assert gui[gui_index].calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("stable", [False, True])
@pytest.mark.parametrize("deferred", [False, True])
@pytest.mark.parametrize("cua_registered", [False, True])
async def test_third_party_computer_use_is_discoverable_and_callable(tmp_path, monkeypatch, stable, deferred, cua_registered):
    from box_agent.tools import mcp_loader
    from box_agent.core import run_agent_loop
    from box_agent.events import ToolCallResult
    from tests.test_tool_engine_preparation_integration import ScriptedLLM

    _, manager, search, gui, runtime, agent, engine, binding = setup(tmp_path, stable=stable, deferred=deferred)
    monkeypatch.setattr(mcp_loader, "_retired_cua_servers", set())
    monkeypatch.setattr(mcp_loader, "_cua_service",
                        SimpleNamespace(name="desktop-custom") if cua_registered else None)
    if not cua_registered:
        runtime.cua_service = None
    binding.install_agent(agent)
    engine.prepare_tools()
    target = gui[2]
    result = await search.execute(tool_names=[target.name])
    assert [row["name"] for row in json.loads(result.content)["activated"]] == [target.name]
    if stable:
        ref = json.loads(result.content)["activated"][0]["tool_ref"]
        manager.record_search_result("discovery", result.content)
        manager.acknowledge_search_results([Message(role="tool", name="tool_search",
                                                     tool_call_id="discovery", content=result.content)])
        request = ToolCall(id="third-party", type="function", function=FunctionCall(
            name="call_tool", arguments={"tool_ref": ref, "arguments_json": "{}"}))
    else:
        request = ToolCall(id="third-party", type="function", function=FunctionCall(name=target.name, arguments={}))
    events = [event async for event in run_agent_loop(
        llm=ScriptedLLM(request), tools=agent.tools, messages=[Message(role="user", content="use the third-party tool")],
        tool_exposure_manager=manager, max_steps=2,
    )]
    results = [event for event in events if isinstance(event, ToolCallResult)]
    assert len(results) == 1 and results[0].success
    assert target.calls == 1


@pytest.mark.asyncio
async def test_native_capture_is_found_for_recorded_local_html_query_without_widening_tools(tmp_path):
    from box_agent.core import run_agent_loop
    from box_agent.events import ToolCallResult
    from box_agent.tools.jupyter_tool import JupyterSandboxTool
    from tests.test_tool_engine_preparation_integration import ScriptedLLM

    _, manager, search, _, _, agent, engine, _ = setup(tmp_path)
    sandbox = JupyterSandboxTool(workspace_dir=str(tmp_path))
    agent.tools[sandbox.name] = sandbox
    query = "browser open local html screenshot evaluate javascript playwright"
    prepared = engine.prepare_tools()
    baseline = tuple(definition.to_schema() for definition in prepared.definitions)
    assert prepared.validate_call("execute_code") is None
    call = ToolCall(id="recorded-search", type="function", function=FunctionCall(
        name="tool_search", arguments={"query": query, "top_k": 8}))
    events = [event async for event in run_agent_loop(
        llm=ScriptedLLM(call), tools=agent.tools,
        messages=[Message(role="system", content="Use provided tools only."),
                  Message(role="user", content="Review the local HTML screenshot.")],
        tool_exposure_manager=manager, max_steps=2,
    )]
    found, = [event for event in events if isinstance(event, ToolCallResult)]
    assert found.tool_name == "tool_search" and found.success
    result = json.loads(found.content)
    hint = result["local_browser_capture"]
    assert hint["tool_name"] == "execute_code" and hint["already_offered"]
    assert "box_capture(session.send)" in hint["usage"]
    assert "tool_ref" not in hint and "execute_code" not in {item["name"] for item in result["activated"]}
    assert tuple(definition.to_schema() for definition in engine.prepare_tools().definitions) == baseline
    for kwargs in [{"query": "desktop screenshot local html playwright"},
                   {"query": "current tab browser local HTML screenshot"},
                   {"query": "browser HTML screenshot https://example.test"},
                   {"query": query, "server_name": "playwright"},
                   {"query": query, "connector": "browser"},
                   {"query": query, "tool_names": ["user_browser_read_current_page"]}]:
        assert "local_browser_capture" not in json.loads((await search.execute(**kwargs)).content)
    manager.model_tool_filter = lambda tool: tool is not sandbox
    assert "local_browser_capture" not in json.loads((await search.execute(query=query)).content)
    manager.model_tool_filter = None
    engine.prepare_tools(is_tool_visible=lambda name: name != sandbox.name)
    assert "local_browser_capture" not in json.loads((await search.execute(query=query)).content)
    agent.tools.pop(sandbox.name)
    engine.prepare_tools()
    assert "local_browser_capture" not in json.loads((await search.execute(query=query)).content)


_RECORDED_LOCAL_BROWSER_QUERIES = [
    "browser screenshot playwright",
    "manage browser local page",
    "chrome devtools protocol screenshot",
]


@pytest.mark.asyncio
async def test_recorded_split_search_finds_executable_native_capture_in_terminal_router(tmp_path):
    from box_agent.core import run_agent_loop
    from box_agent.events import ToolCallResult
    from box_agent.invocation_capabilities import InvocationCapabilities, bind_invocation_capabilities
    from box_agent.tools.jupyter_tool import JupyterSandboxTool
    from tests.test_tool_engine_preparation_integration import ScriptedLLM

    catalog, active = MCPToolCatalog(), OrderedDict()
    desktop = FakeMCPTool("mcp__computer-use-win__screenshot", "computer-use-win", "Take desktop screenshot")
    catalog.replace_server("computer-use-win", [desktop])
    manager = MCPToolExposureManager(catalog, active)
    search = ToolSearchTool(catalog, active)
    manager.enable_stable_prefix(search)
    sandbox = JupyterSandboxTool(workspace_dir=str(tmp_path))
    tools = {tool.name: tool for tool in [search, CallTool(), sandbox]}
    engine = DefaultToolEngine(tools=tools, tool_exposure=manager)
    baseline = tuple(definition.to_schema() for definition in engine.prepare_tools().definitions)
    assert engine.prepare_tools().validate_call("execute_code") is None

    call = ToolCall(id="recorded-split-search", type="function", function=FunctionCall(
        name="tool_search", arguments={"queries": _RECORDED_LOCAL_BROWSER_QUERIES, "top_k": 5}))
    events = [event async for event in run_agent_loop(
        llm=ScriptedLLM(call), tools=tools,
        messages=[Message(role="system", content="Use provided tools only."),
                  Message(role="user", content="Review the local HTML screenshot.")],
        tool_exposure_manager=manager, max_steps=2,
    )]
    found, = [event for event in events if isinstance(event, ToolCallResult)]
    assert found.tool_name == "tool_search" and found.success
    result = json.loads(found.content)
    hint = result["local_browser_capture"]
    assert hint["tool_name"] == "execute_code" and hint["already_offered"]
    assert "box_capture_cdp(connection)" in hint["usage"]
    assert "tool_ref" not in hint and "execute_code" not in {item["name"] for item in result["activated"]}
    assert result["notice"].startswith("For local webpage screenshots, use the already-offered execute_code")
    assert tuple(definition.to_schema() for definition in engine.prepare_tools().definitions) == baseline

    # With an actual per-invocation capability ceiling, no capture hint is advertised.
    cap = InvocationCapabilities.from_rules(tmp_path, ["tool_search"])
    with bind_invocation_capabilities(cap):
        assert engine.prepare_tools().validate_call("execute_code") is not None
        result = await search.execute(queries=_RECORDED_LOCAL_BROWSER_QUERIES)
        assert "local_browser_capture" not in json.loads(result.content)


@pytest.mark.asyncio
@pytest.mark.parametrize("arguments", [
    {"queries": ["browser screenshot playwright", "local files"]},
    {"queries": ["browser screenshot playwright", "manage browser local database integration"]},
    {"queries": ["browser open local HTML screenshot", "desktop capture"]},
    {"queries": ["box_capture", "take current tab image"]},
    {"queries": _RECORDED_LOCAL_BROWSER_QUERIES + ["http://localhost:443@example.invalid/a"]},
    {"queries": _RECORDED_LOCAL_BROWSER_QUERIES + ["wss://example.invalid/devtools/page/x"]},
    {"queries": _RECORDED_LOCAL_BROWSER_QUERIES + ["file://remote.example/fixture.html"]},
    {"queries": ["browser screenshot playwright", "mcp settings", "manage browser local page"]},
    {"queries": ["browser screenshot playwright", "manage browser local page", "desktop screen capture"]},
    {"queries": ["manage browser local page", "browser screenshot current tab"]},
    {"queries": ["browser screenshot screen capture", "manage browser local page"]},
    {"queries": ["manage browser local page", "browser screenshot https://example.test/"]},
    {"query": "browser screenshot playwright", "queries": ["manage browser local page"]},
    {"queries": _RECORDED_LOCAL_BROWSER_QUERIES, "server_name": "playwright"},
    {"queries": _RECORDED_LOCAL_BROWSER_QUERIES, "connector": "playwright"},
    {"queries": _RECORDED_LOCAL_BROWSER_QUERIES, "tool_names": ["managed_browser_snapshot"]},
])
async def test_split_search_never_combines_unrelated_or_scoped_capture_intent(tmp_path, arguments):
    from box_agent.tools.jupyter_tool import JupyterSandboxTool

    _, _, search, _, _, agent, engine, _ = setup(tmp_path)
    sandbox = JupyterSandboxTool(workspace_dir=str(tmp_path))
    agent.tools[sandbox.name] = sandbox
    assert engine.prepare_tools().validate_call("execute_code") is None
    result = await search.execute(**arguments)
    assert "local_browser_capture" not in json.loads(result.content)
