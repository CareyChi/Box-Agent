"""U18a：/mcp 与 /agents 管理面板（ui.md §5.6）。

用假 terminal 与假服务驱动面板：覆盖分组、状态词、空态、详情动作、失败提示与 Esc 返回。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from box_agent import cli_settings, terminal_mcp
from box_agent.agent_profiles import AgentProfile
from box_agent.cli_agents_panel import AGENTS_TITLE, NO_AGENTS, agents_panel
from box_agent.cli_commands import CommandOutcome
from box_agent.cli_mcp_panel import MCP_TITLE, NO_SERVERS, mcp_panel, status_word


USER_SERVERS = [
    {"name": "docs", "owner": "user", "state": "connected", "enabled": True, "tool_count": 2,
     "tools": ["search", "fetch"], "transport": "stdio", "error": None},
    {"name": "old", "owner": "user", "state": "disabled", "enabled": False, "tool_count": 0,
     "tools": [], "transport": "stdio", "error": None},
]

PROJECT_SERVERS = [
    {"name": "local", "state": "pending", "approved": False, "toolCount": 0,
     "fingerprint": "abc", "sourcePath": "/work/.mcp.json"},
]

PROJECT_CONFIG = [{"name": "local", "config": {"type": "stdio"}}]


class _FakeTerminal:
    """记录面板调用，并按调用顺序返回预置结果。"""

    def __init__(self, results) -> None:
        self.results = list(results)
        self.choose_calls: list[dict] = []
        self.panel_calls: list[dict] = []

    def columns(self) -> int:
        return 80

    async def choose(self, title, values, current=None, description="", **kwargs):
        self.choose_calls.append({
            "title": title, "values": list(values), "current": current,
            "groups": kwargs.get("groups"),
        })
        return self.results.pop(0) if self.results else None

    async def show_panel(self, title, tabs, *, initial=0):
        self.panel_calls.append({"title": title, "tabs": list(tabs), "initial": initial})
        return self.results.pop(0) if self.results else None


class _FakeSession:
    def __init__(self, project_mcp: object | None = object()) -> None:
        self.config = object()
        self.project_mcp = project_mcp
        self.agent = type("_Agent", (), {"tools": {}})()


class _FakeController:
    """只提供面板用到的控制器属性；dispatch 记录调用并返回预置结果。"""

    def __init__(self, terminal, *, profiles=(), current="original", workspace=None, outcome=None,
                 project_mcp: object | None = object()) -> None:
        self.terminal = terminal
        self.session = _FakeSession(project_mcp)
        self.registry = type("_Registry", (), {"list": lambda self: list(profiles)})()
        self.settings = type("_Settings", (), {"agent": current})()
        self.workspace = workspace or Path(".")
        self.outcome = outcome if outcome is not None else CommandOutcome()
        self.dispatch_calls: list[str] = []

    async def dispatch(self, text):
        self.dispatch_calls.append(text)
        return self.outcome


def _install_manage_mcp(monkeypatch, responses):
    """替换 terminal_mcp.manage_mcp：记录调用并返回预置结果或抛出预置异常。"""

    calls: list[dict] = []

    async def fake_manage_mcp(config, action, *, name="", server_config=None, session=None, scope="user"):
        calls.append({"action": action, "name": name, "scope": scope})
        result = responses[(scope, action)]
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(terminal_mcp, "manage_mcp", fake_manage_mcp)
    return calls


def _mcp_responses(*, user=None, project=None, project_config=None):
    responses = {
        ("user", "status"): {"success": True, "servers": user or []},
        ("project", "status"): project or {"generation": 1, "servers": [], "diagnostics": []},
        ("project", "list"): {"success": True, "scope": "project", "path": "/work/.mcp.json",
                              "servers": project_config or []},
    }
    return responses


def _profiles():
    return [
        AgentProfile("original", "Original Box-Agent behavior"),
        AgentProfile("mine", "My agent", source="user", model="gpt-5"),
        AgentProfile("proj", "Project agent", source="project"),
    ]


def test_status_words_use_the_documented_symbols():
    assert status_word("connected") == "✔ connected"
    assert status_word("failed") == "✘ failed"
    assert status_word("disabled") == "○ disabled"
    assert status_word("pending") == "pending"


def test_mcp_panel_groups_user_and_project_servers(monkeypatch):
    _install_manage_mcp(monkeypatch, _mcp_responses(
        user=USER_SERVERS,
        project={"generation": 1, "servers": PROJECT_SERVERS, "diagnostics": []},
        project_config=PROJECT_CONFIG,
    ))
    terminal = _FakeTerminal([None])
    controller = _FakeController(terminal)

    asyncio.run(mcp_panel(controller))

    call = terminal.choose_calls[0]
    assert call["title"] == MCP_TITLE
    assert call["values"] == [
        ("user:docs", "docs · ✔ connected"),
        ("user:old", "old · ○ disabled"),
        ("project:local", "local · pending"),
    ]
    assert call["groups"] == {
        "user:docs": "User", "user:old": "User", "project:local": "Project",
    }


def test_mcp_panel_lists_only_user_servers_without_a_project_runtime(monkeypatch):
    _install_manage_mcp(monkeypatch, _mcp_responses(
        user=USER_SERVERS,
        project={"generation": 1, "servers": PROJECT_SERVERS, "diagnostics": []},
        project_config=PROJECT_CONFIG,
    ))
    terminal = _FakeTerminal([None])
    controller = _FakeController(terminal, project_mcp=None)

    asyncio.run(mcp_panel(controller))

    call = terminal.choose_calls[0]
    assert call["values"] == [
        ("user:docs", "docs · ✔ connected"),
        ("user:old", "old · ○ disabled"),
    ]


def test_mcp_panel_shows_the_empty_state(monkeypatch):
    _install_manage_mcp(monkeypatch, _mcp_responses())
    terminal = _FakeTerminal([])
    controller = _FakeController(terminal)

    asyncio.run(mcp_panel(controller))

    assert terminal.choose_calls == []
    assert terminal.panel_calls[0]["tabs"][0].lines == [NO_SERVERS]


def test_mcp_detail_lists_information_and_state_dependent_actions(monkeypatch):
    responses = _mcp_responses(user=USER_SERVERS)
    responses[("user", "reconnect")] = {"success": True, "servers": []}
    _install_manage_mcp(monkeypatch, responses)
    terminal = _FakeTerminal(["user:docs", (1, "reconnect"), None, None])
    controller = _FakeController(terminal)

    asyncio.run(mcp_panel(controller))

    tabs = terminal.panel_calls[0]["tabs"]
    assert [tab.title for tab in tabs] == ["Details", "Actions"]
    assert tabs[0].lines == ["Status: ✔ connected", "Transport: stdio", "Tools: 2"]
    assert tabs[1].values == [
        ("view_tools", "View tools"), ("reconnect", "Reconnect"), ("disable", "Disable"),
    ]


def test_mcp_action_runs_through_the_manage_mcp_service(monkeypatch):
    responses = _mcp_responses(user=USER_SERVERS)
    responses[("user", "reconnect")] = {"success": True, "servers": []}
    calls = _install_manage_mcp(monkeypatch, responses)
    terminal = _FakeTerminal(["user:docs", (1, "reconnect"), None, None])
    controller = _FakeController(terminal)

    asyncio.run(mcp_panel(controller))

    assert {"action": "reconnect", "name": "docs", "scope": "user"} in calls
    assert terminal.panel_calls[1]["tabs"][0].lines[0] == "Reconnected"


def test_mcp_action_failure_shows_the_reason_and_stays_in_the_panel(monkeypatch):
    responses = _mcp_responses(user=USER_SERVERS)
    responses[("user", "reconnect")] = ValueError(
        "Finish or interrupt the current turn before changing tools")
    _install_manage_mcp(monkeypatch, responses)
    terminal = _FakeTerminal(["user:docs", (1, "reconnect"), None, None])
    controller = _FakeController(terminal)

    asyncio.run(mcp_panel(controller))

    assert len(terminal.panel_calls) == 2
    assert terminal.panel_calls[1]["tabs"][0].lines[0] == (
        "Error: Finish or interrupt the current turn before changing tools")


def test_mcp_escape_returns_to_the_list_and_closes_the_panel(monkeypatch):
    _install_manage_mcp(monkeypatch, _mcp_responses(user=USER_SERVERS))
    terminal = _FakeTerminal(["user:docs", None, None])
    controller = _FakeController(terminal)

    asyncio.run(mcp_panel(controller))

    # 详情页 Esc 回到列表，列表 Esc 关闭面板。
    assert len(terminal.panel_calls) == 1
    assert len(terminal.choose_calls) == 2


def test_mcp_view_tools_lists_the_connected_tools(monkeypatch):
    _install_manage_mcp(monkeypatch, _mcp_responses(user=USER_SERVERS))
    terminal = _FakeTerminal(["user:docs", (1, "view_tools"), None, None, None])
    controller = _FakeController(terminal)

    asyncio.run(mcp_panel(controller))

    tools_panel = terminal.panel_calls[1]
    assert tools_panel["title"] == "docs tools"
    assert tools_panel["tabs"][0].lines == ["search", "fetch"]


def test_agents_panel_groups_by_source_and_marks_the_current_agent():
    terminal = _FakeTerminal([None])
    controller = _FakeController(terminal, profiles=_profiles(), current="mine")

    result = asyncio.run(agents_panel(controller))

    call = terminal.choose_calls[0]
    assert call["title"] == AGENTS_TITLE
    assert call["values"] == [
        ("proj", "proj · inherit"),
        ("mine", "mine · gpt-5 ✔"),
        ("original", "original · inherit"),
    ]
    assert call["groups"] == {"proj": "Project", "mine": "User", "original": "Built-in"}
    assert call["current"] == "mine"
    assert result == CommandOutcome()


def test_agents_panel_shows_the_empty_state():
    terminal = _FakeTerminal([])
    controller = _FakeController(terminal, profiles=[])

    asyncio.run(agents_panel(controller))

    assert terminal.choose_calls == []
    assert terminal.panel_calls[0]["tabs"][0].lines == [NO_AGENTS]


def test_agents_detail_lists_description_model_effort_mode_tools_and_source():
    terminal = _FakeTerminal(["mine", None, None])
    controller = _FakeController(terminal, profiles=_profiles(), current="original")

    asyncio.run(agents_panel(controller))

    tabs = terminal.panel_calls[0]["tabs"]
    assert [tab.title for tab in tabs] == ["Details", "Actions"]
    assert tabs[0].lines == [
        "Description: My agent",
        "Model: gpt-5",
        "Effort: inherit",
        "Permission mode: inherit",
        "Tools: all",
        "Source: User",
    ]
    assert tabs[1].values == [
        ("use", "Use in this session"), ("set_default", "Set as default"),
        ("delete", "Delete"),
    ]


def test_agents_detail_shows_none_for_an_agent_without_tools():
    """tools 为空元组表示没有工具权限，与继承全部工具（None）不同。"""

    terminal = _FakeTerminal(["locked", None, None])
    controller = _FakeController(terminal, profiles=[AgentProfile("locked", "Locked agent",
                                                                  tools=[])],
                                  current="original")

    asyncio.run(agents_panel(controller))

    tabs = terminal.panel_calls[0]["tabs"]
    assert tabs[0].lines == [
        "Description: Locked agent",
        "Model: inherit",
        "Effort: inherit",
        "Permission mode: inherit",
        "Tools: none",
        "Source: Built-in",
    ]
    assert tabs[1].values == [("use", "Use in this session"), ("set_default", "Set as default")]


def test_agents_detail_shows_all_for_an_agent_that_inherits_every_tool():
    terminal = _FakeTerminal(["original", None, None])
    controller = _FakeController(terminal, profiles=[AgentProfile("original", "Original")],
                                  current="original")

    asyncio.run(agents_panel(controller))

    assert "Tools: all" in terminal.panel_calls[0]["tabs"][0].lines


def test_use_in_this_session_returns_the_agent_command_result():
    terminal = _FakeTerminal(["mine", (1, "use")])
    expected = CommandOutcome(prompt="switched")
    controller = _FakeController(terminal, profiles=_profiles(), current="original", outcome=expected)

    result = asyncio.run(agents_panel(controller))

    assert result is expected
    assert controller.dispatch_calls == ["/agent mine"]


def test_set_as_default_saves_through_the_agents_default_path(monkeypatch, tmp_path):
    saved: dict = {}

    async def fake_asave_settings(values, *, workspace, scope="user", home=None):
        saved.update({"values": dict(values), "workspace": workspace, "scope": scope})
        return tmp_path / "settings.json"

    monkeypatch.setattr(cli_settings, "asave_settings", fake_asave_settings)
    terminal = _FakeTerminal(["mine", (1, "set_default"), None, None])
    controller = _FakeController(terminal, profiles=_profiles(), current="original", workspace=tmp_path)

    result = asyncio.run(agents_panel(controller))

    assert saved == {"values": {"agent": "mine"}, "workspace": tmp_path, "scope": "user"}
    assert result == CommandOutcome()
    # 保存后停留在详情页，并显示保存结果。
    assert len(terminal.panel_calls) == 2
    assert terminal.panel_calls[1]["tabs"][0].lines[0] == f"Saved {tmp_path / 'settings.json'}"


def test_agents_escape_returns_to_the_list_and_closes_the_panel():
    terminal = _FakeTerminal(["mine", None, None])
    controller = _FakeController(terminal, profiles=_profiles(), current="original")

    result = asyncio.run(agents_panel(controller))

    assert len(terminal.panel_calls) == 1
    assert len(terminal.choose_calls) == 2
    assert result == CommandOutcome()


def test_mcp_project_enable_approves_through_the_project_scope(monkeypatch):
    responses = _mcp_responses(
        user=USER_SERVERS,
        project={"generation": 1, "servers": PROJECT_SERVERS, "diagnostics": []},
        project_config=PROJECT_CONFIG,
    )
    responses[("project", "enable")] = {"generation": 1, "servers": PROJECT_SERVERS, "diagnostics": []}
    calls = _install_manage_mcp(monkeypatch, responses)
    terminal = _FakeTerminal(["project:local", (1, "enable"), None, None])
    controller = _FakeController(terminal)

    asyncio.run(mcp_panel(controller))

    assert {"action": "enable", "name": "local", "scope": "project"} in calls


def test_mcp_list_failure_shows_the_reason_instead_of_crashing(monkeypatch):
    responses = _mcp_responses(user=USER_SERVERS)
    responses[("user", "status")] = ValueError("MCP configuration must contain an mcpServers object")
    _install_manage_mcp(monkeypatch, responses)
    terminal = _FakeTerminal([])
    controller = _FakeController(terminal)

    asyncio.run(mcp_panel(controller))

    assert terminal.choose_calls == []
    assert terminal.panel_calls[0]["tabs"][0].lines == [
        "Error: MCP configuration must contain an mcpServers object"
    ]


def test_agents_action_failure_shows_the_reason_and_stays_in_the_panel(monkeypatch):
    async def fake_asave_settings(values, *, workspace, scope="user", home=None):
        raise OSError("The settings file is in use")

    monkeypatch.setattr(cli_settings, "asave_settings", fake_asave_settings)
    terminal = _FakeTerminal(["mine", (1, "set_default"), None, None])
    controller = _FakeController(terminal, profiles=_profiles(), current="original")

    result = asyncio.run(agents_panel(controller))

    assert terminal.panel_calls[1]["tabs"][0].lines[0] == "Error: The settings file is in use"
    assert result == CommandOutcome()


def test_agents_use_failure_shows_the_reason_and_stays_in_the_panel():
    class _Failing(_FakeController):
        async def dispatch(self, text):
            raise ValueError("Unknown Agent: ghost")

    terminal = _FakeTerminal(["mine", (1, "use"), None, None])
    controller = _Failing(terminal, profiles=_profiles(), current="original")

    result = asyncio.run(agents_panel(controller))

    assert terminal.panel_calls[1]["tabs"][0].lines[0] == "Error: Unknown Agent: ghost"
    assert result == CommandOutcome()

