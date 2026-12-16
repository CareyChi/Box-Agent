"""设置热重载通过真实终端入口保留会话，并隔离重复的启动输出。"""

import asyncio
import json
import sys

import yaml

from box_agent import cli, cli_commands, cli_panels
from box_agent.cli_input import TerminalInput
from box_agent.cli_screen import TerminalDisplay
from box_agent.tools import mcp_loader
from tests.test_cli_experience_process import terminal_process
from tests.test_cli_selector import FixedSizeOutput


def test_real_settings_reload_is_quiet_and_repaints_history(terminal_process, tmp_path, monkeypatch, capfd):
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input

    case = terminal_process
    case["behavior"]["number_replies"] = True
    for key in ("BOX_AGENT_MCP_CONFIG_PATH", "BOX_AGENT_USER_MCP_CONFIG_PATH", "BOX_AGENT_SYSTEM_MCP_CONFIG_PATH",
                "BOX_AGENT_CONNECTOR_MCP_CONFIG_PATH", "BOX_AGENT_CUA_RUNTIME_CONFIG"):
        monkeypatch.delenv(key, raising=False)
    for key in ("BOX_AGENT_HOME", "HOME", "USERPROFILE", "TERM", "NO_COLOR"):
        monkeypatch.setenv(key, case["env"][key])

    monkeypatch.setenv("BOX_AGENT_OBSIDIAN_CONFIG", str(case["home"] / "config" / "obsidian.json"))
    settings = case["home"] / "settings.json"
    settings.write_text('{"tui":"fullscreen","reduce_test_tasks":false}', encoding="utf-8")
    server = tmp_path / "settings-mcp.py"
    server.write_text(
        "import sys\nfrom mcp.server.fastmcp import FastMCP\n"
        "print('FIXTURE_STDIO_BOOTSTRAP', file=sys.stderr, flush=True)\n"
        "mcp = FastMCP('settings-fixture')\n"
        "@mcp.tool()\ndef ping() -> str:\n    return 'ok'\n"
        "mcp.run(transport='stdio')\n",
        encoding="utf-8",
    )
    mcp_path = case["home"] / "config" / "mcp.json"
    mcp_path.parent.mkdir(exist_ok=True)
    mcp_path.write_text(json.dumps({"boxAgentManagedMcpVersion": 1, "mcpServers": {
        "settings-fixture": {"command": sys.executable, "args": [str(server)]},
        "mcp-server-askecho-search-infinity": {"disabled": True},
        "box-agent-web-extract": {"disabled": True},
    }}), encoding="utf-8")
    config = yaml.safe_load(case["config"].read_text(encoding="utf-8"))
    # 本文件已导入 CLI，路径默认值可能早于临时 BOX_AGENT_HOME 求值。
    config["agent"].update(memory_dir="memory", workspace_dir="workspace")
    config["tools"].update(enable_mcp=True, mcp_config_path=str(mcp_path))
    case["config"].write_text(yaml.safe_dump(config), encoding="utf-8")

    original_display = TerminalDisplay.__init__
    original_boot = cli._run_agent_session
    original_interactive = cli._run_interactive_terminal
    original_connect = mcp_loader.MCPServerConnection._connect_stdio
    original_panel = TerminalInput.show_panel
    phases = []
    prompts = [
        iter(["Prior turn survives settings reload", "/config"]),
        iter(["Second turn sees updated settings", "/exit"]),
    ]

    def allow_test_fullscreen(self, mode):
        original_display(self, mode)
        self._capable = True

    async def boot(*args, **kwargs):
        phases.append({"entered": asyncio.Event(), "panel_calls": 0, "screens": []})
        return await original_boot(*args, **kwargs)

    async def connect(self):
        if len(phases) == 2:
            # 重启阶段等到备用屏接管后才接通，覆盖后台日志污染的路径。
            await asyncio.wait_for(phases[-1]["entered"].wait(), 15)
        return await original_connect(self)

    async def interactive(*args, **kwargs):
        phase = phases[-1]
        phase.update(id=kwargs["session_id"], mcp=kwargs["mcp_task"], renderer=args[0].agent._cli_renderer)
        assert phase["mcp"] is not None
        if len(phases) == 1:
            # 冷启动正常显示加载进度，初始化完成后才进入欢迎屏。
            await asyncio.wait_for(asyncio.shield(phase["mcp"]), 15)
        return await original_interactive(*args, **kwargs)

    async def read(self, **kwargs):
        while self._busy:
            await asyncio.sleep(0.02)  # 正在处理输入时不抢发下一条命令。
        phase = phases[-1]
        phase["entered"].set()
        await asyncio.wait_for(asyncio.shield(phase["mcp"]), 15)
        screen = self.display._screen._transcript
        phase["screens"].append("\n".join(entry.display_text(104) for entry in screen._entries))
        return next(prompts[len(phases) - 1])

    async def panel(self, title, tabs, *args, **kwargs):
        if title == "Settings":
            phase = phases[-1]
            phase["panel_calls"] += 1
            if phase["panel_calls"] == 1:
                index = next(i for i, (key, _) in enumerate(tabs[1].values) if key == "reduce_test_tasks")
                pipe.send_text("\x1b[B" * index + "\r")
            else:
                pipe.send_text("\x1b")
        return await asyncio.wait_for(original_panel(self, title, tabs, *args, **kwargs), 8)

    monkeypatch.setattr(TerminalDisplay, "__init__", allow_test_fullscreen)
    monkeypatch.setattr(cli, "_run_agent_session", boot)
    monkeypatch.setattr(cli, "_run_interactive_terminal", interactive)
    monkeypatch.setattr(mcp_loader.MCPServerConnection, "_connect_stdio", connect)
    monkeypatch.setattr(TerminalInput, "read", read)
    monkeypatch.setattr(TerminalInput, "show_panel", panel)
    monkeypatch.setattr(cli_panels, "interactive_panels", lambda: True)
    monkeypatch.setattr(cli_commands, "interactive_panels", lambda: True)
    monkeypatch.setattr(sys, "argv", ["box-agent", *case["base"][3:], "--session-id", "settings-reload"])
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=FixedSizeOutput(104)):
        assert cli.main() == 0

    cold, reload = phases
    assert cold["id"] == reload["id"] == "settings-reload"
    assert json.loads(settings.read_text(encoding="utf-8"))["reduce_test_tasks"] is True
    first_repaint = reload["screens"][0]
    assert first_repaint.count("Prior turn survives settings reload") == 1
    assert first_repaint.count("Hello from fixture #1") == 1
    assert first_repaint.count("Box Agent") == 1
    assert all(text not in first_repaint for text in (
        "[mcp]", "FIXTURE_STDIO_BOOTSTRAP", "Skipping disabled server", "Total MCP tools loaded",
    ))
    stderr = capfd.readouterr().err
    assert stderr.count("connect:initialized server='settings-fixture'") == 1  # 冷启动仍显示进度。
    entries = reload["renderer"].transcript.entries
    assert sum(entry.kind == "user" and entry.payload == "Prior turn survives settings reload" for entry in entries) == 1
    old, new = case["requests"]
    marker = "Before delivery, combine the key acceptance checks"
    assert marker not in json.dumps(old)
    assert json.dumps(new).count(marker) == 1
    assert any(message["content"] == "Prior turn survives settings reload" for message in new["messages"])
