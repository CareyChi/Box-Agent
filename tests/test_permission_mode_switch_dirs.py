from types import SimpleNamespace

import pytest

from box_agent.agent import Agent
from box_agent.agent_profiles import set_permission_mode
from box_agent.agent_session import AgentSession
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.plugins.builtins import SessionResources
from box_agent.session_context import HostBindings, SessionContext, SessionOptions
from box_agent.tools.file_tools import ReadTool, WriteTool


@pytest.mark.parametrize("switch_during_run", [False, True])
async def test_extra_directories_survive_permission_mode_switches(tmp_path, switch_during_run):
    workspace = tmp_path / "workspace"
    added = tmp_path / "added"
    outside = tmp_path / "outside"
    for directory in (workspace, added, outside):
        directory.mkdir()

    allowed_file = added / "input.txt"
    allowed_file.write_text("added directory content", encoding="utf-8")
    denied_file = outside / "input.txt"
    denied_file.write_text("outside directory content", encoding="utf-8")

    reader = ReadTool(str(workspace), allow_full_access=False)
    writer = WriteTool(str(workspace), allow_full_access=False)
    tools = [reader, writer]
    config = Config(llm=LLMConfig(api_key="fixture"), agent=AgentConfig(), tools=ToolsConfig())
    agent = Agent(object(), "Box-Agent", tools, workspace_dir=str(workspace),
                  enable_builtin_tools=False)
    session = AgentSession(agent, config=config)
    options = SessionOptions(profile="cli", workspace_dir=workspace,
                             extra_allowed_directories=(str(added),))
    resources = SessionResources(SessionContext(config, options, HostBindings()), tools=tools)
    session.plugin_session = SimpleNamespace(resources=resources)

    for index, mode in enumerate(("default", "acceptEdits", "plan", "default")):
        session.turn_active = switch_during_run and index > 0
        await set_permission_mode(session, mode, interactive_terminal=True)
        assert session.permission_mode == mode
        allowed = await reader.execute(path=str(allowed_file))
        assert allowed.success and "added directory content" in allowed.content
        denied = await reader.execute(path=str(denied_file))
        assert not denied.success and "outside directory content" not in (denied.content or "")

        if mode != "plan":
            allowed_write = added / f"write-{index}.txt"
            denied_write = outside / allowed_write.name
            assert (await writer.execute(path=str(allowed_write), content=mode)).success
            assert allowed_write.read_text(encoding="utf-8") == mode
            assert not (await writer.execute(path=str(denied_write), content=mode)).success
            assert not denied_write.exists()
