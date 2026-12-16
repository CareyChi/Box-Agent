"""设置面板通过真实读写和控制器验收，配置均位于隔离的临时用户目录。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
import yaml
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from box_agent.cli_input import TerminalInput
from box_agent.cli_panels import CONFIG_KEYS
from box_agent.cli_settings import SETTING_KEYS, load_settings, save_settings
from box_agent.cli_statusline import load_status_line_config
from box_agent.config import Config
from box_agent.settings_store import SettingsConflictError
from box_agent.terminal_config_settings import Configuration, OPTIONS
from tests.test_cli_commands import _PanelTerminal, _panel_controller, _saved_settings


class Dialog(_PanelTerminal):
    def __init__(self, *rows, choices=(), inputs=()):
        super().__init__([(1, key) for key in rows], choices=choices)
        self.inputs = iter(inputs)
        self.prompts = []

    async def choose(self, title, values, current=None, **kwargs):
        return await super().choose(title, values, current)

    async def prompt_panel_text(self, title, **kwargs):
        self.prompts.append((title, kwargs))
        return next(self.inputs)


@pytest.fixture
def config_file(tmp_path, monkeypatch):
    home = tmp_path / "state"
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    path = home / "config" / "terminal-config.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("api_key: hidden-service-token\nmodel: test\n", encoding="utf-8")
    return path


def test_coverage_includes_terminal_and_supported_yaml_fields():
    assert set(CONFIG_KEYS) == SETTING_KEYS
    excluded = {
        "agent.memory_desktop", "officev3", "tools.allow_full_access", "tools.permission_mode",
        "tools.enable_todo", "tool_limits.sub_agent.legacy_max_steps",
    }

    def verify(node, prefix):
        for name, info in node.model_fields.items():
            key = f"{prefix}.{name}" if prefix else name
            if key in OPTIONS or key in excluded:
                continue
            assert hasattr(info.annotation, "model_fields"), f"设置面板缺少 {key}"
            verify(info.annotation, key)

    verify(Config, "")
    assert OPTIONS["llm.image_input"].choices == (True, False)
    assert "desktop" not in OPTIONS["agent.memory_backend_type"].choices


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["default", "plan", "acceptEdits", "full"])
async def test_user_default_never_changes_live_session(tmp_path, monkeypatch, mode):
    terminal = Dialog("default_permission_mode", choices=[mode, "save"])
    controller, writes = _panel_controller(tmp_path, monkeypatch, terminal)
    await controller.dispatch("/config")
    assert _saved_settings(tmp_path) == {"permission_mode": mode}
    assert load_settings(tmp_path).permission_mode == mode
    assert controller.settings.permission_mode == "default"
    assert not writes
    assert ("default_permission_mode", f"默认权限模式  {mode}") in terminal.panels[-1][1][1].values
    if mode == "full":
        assert terminal.choices[-1][-1] == "cancel"
    save_settings({"permission_mode": "plan"}, scope="project", workspace=tmp_path)
    assert load_settings(tmp_path).permission_mode == "plan"


@pytest.mark.asyncio
async def test_cancel_full_and_current_mode_do_not_persist(tmp_path, monkeypatch):
    terminal = Dialog("default_permission_mode", "permission_mode", choices=["full", "cancel", "plan"])
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    applied = []

    async def apply(key, value):
        applied.append((key, value))

    controller.apply_setting = apply
    controller.cyclable_permission_modes = lambda: ["default", "plan"]
    await controller.dispatch("/settings")
    assert not (tmp_path / "state/settings.json").exists()
    assert applied == [("permission_mode", "plan")]


@pytest.mark.asyncio
async def test_numeric_controls_and_invalid_edits(tmp_path, monkeypatch):
    terminal = Dialog("compact_threshold", "token_budget", "compact_threshold", "token_budget",
                      inputs=["0.73", "89000", "nan", "-2"])
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    applied = []

    async def apply(key, value, **kwargs):
        applied.append((key, value))

    controller.apply_setting = apply
    await controller.dispatch("/settings")
    assert _saved_settings(tmp_path) == {"compact_threshold": 0.73, "token_budget": 89000}
    assert applied == [("compact_threshold", 0.73), ("token_budget", 89000)]
    controller.terminal = Dialog("compact_threshold", inputs=[""])
    await controller.dispatch("/settings")
    assert load_settings(tmp_path).compact_threshold is None


@pytest.mark.asyncio
async def test_tui_and_model_profile_revision_use_activation(tmp_path, monkeypatch):
    terminal = Dialog("tui", "model_profile_revision", choices=["default"], inputs=["revision-2"])
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    display = SimpleNamespace(mode="fullscreen")
    display.switch = lambda mode: setattr(display, "mode", mode)
    terminal.display = display
    receipt = {"model": "first", "profile_revision": "revision-2", "effort": "high"}
    calls = []

    async def close():
        calls.append("close")

    async def prepare(session, model, profile_revision):
        calls.append((model, profile_revision))
        return SimpleNamespace(receipt=receipt, commit=lambda: receipt, aclose=close)

    monkeypatch.setattr("box_agent.terminal_models.prepare_model_selection", prepare)
    await controller.dispatch("/config")
    assert calls == [("first", "revision-2"), "close"]
    assert display.mode == "default"
    assert _saved_settings(tmp_path) == {
        "model": "first", "model_profile_revision": "revision-2", "effort": "high", "tui": "default",
    }


@pytest.mark.asyncio
async def test_user_status_command_must_be_confirmed_and_is_never_echoed(tmp_path, monkeypatch):
    terminal = Dialog("statusLine", "statusLine", choices=["command", "save", "padding", "save"],
                      inputs=["echo private-command", "5"])
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    await controller.dispatch("/config")
    assert terminal.prompts[0][1]["secret"]
    assert "private-command" not in repr((terminal.choices, terminal.prompts, terminal.panels))
    assert _saved_settings(tmp_path) == {
        "statusLine": {"type": "command", "command": "echo private-command", "padding": 5},
    }
    controller.terminal = Dialog("statusLine", choices=["remove", "cancel"])
    await controller.dispatch("/config")
    assert load_status_line_config(tmp_path).padding == 5
    controller.terminal = Dialog("statusLine", choices=["remove", "save"])
    await controller.dispatch("/config")
    assert load_status_line_config(tmp_path) is None


def test_legacy_status_command_does_not_become_active(config_file, tmp_path):
    legacy = config_file.with_name("cli-settings.json")
    legacy.write_text('{"statusLine":{"type":"command","command":"no-run"},"theme":"light"}', encoding="utf-8")
    assert load_status_line_config(tmp_path) is None
    save_settings({"token_budget": 89000}, workspace=tmp_path)
    assert load_status_line_config(tmp_path) is None
    assert _saved_settings(tmp_path) == {"theme": "light", "token_budget": 89000}


@pytest.mark.asyncio
async def test_advanced_menu_updates_actual_yaml_only_after_save(config_file, tmp_path, monkeypatch):
    config_file.write_text(config_file.read_text("utf-8") +
                           "hooks: ['nonexistent_module:hook']\nplugins: {mock: {private: hidden-value}}\n"
                           "api_base: 'https://example.test/hidden-path'\n", encoding="utf-8")
    terminal = Dialog("advanced", choices=[
        "tools.enable_mcp", "True", "cancel", "llm.image_input", "False", "save",
        "agent.max_parallel_tools", "save", "llm.api_key", "cancel", None,
    ], inputs=["9", "hidden-new"])
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    controller.config_path = config_file
    await controller.dispatch("/config")
    data = yaml.safe_load(config_file.read_text("utf-8"))
    assert data["image_input"] is False
    assert data["agent"] == {"max_parallel_tools": 9}
    assert not ({"tools", "lite_llm", "officev3", "llm"} & data.keys())
    assert data["api_key"] == "hidden-service-token"
    assert data["plugins"] == {"mock": {"private": "hidden-value"}}
    assert not config_file.with_name("config.yaml").exists()
    assert "hidden-" not in repr((terminal.choices, terminal.prompts))
    assert terminal.prompts[-1][1]["secret"] and not terminal.prompts[-1][1]["initial"]


def test_flat_and_nested_agent_layout_and_cas(config_file):
    config_file.write_text(config_file.read_text("utf-8") + """
max_parallel_tools: 17
max_steps: 123
agent:
  max_steps: 8
  memory_external:
    base_url: https://memory.example
    headers: {token: private}
    read: {path: /lookup, request: {auth: token}}
unknown: {keep: yes}
""", encoding="utf-8")
    snapshot = Configuration.read(config_file)
    snapshot.save("agent.max_parallel_tools", 19)
    with pytest.raises(SettingsConflictError):
        snapshot.save("agent.max_steps", 55)
    Configuration.read(config_file).save("agent.max_steps", 13)
    Configuration.read(config_file).save("agent.memory_external.base_url", "https://new.example", replacement={})
    data = yaml.safe_load(config_file.read_text("utf-8"))
    assert data["max_parallel_tools"] == 19 and "max_parallel_tools" not in data["agent"]
    assert data["max_steps"] == 123 and data["agent"]["max_steps"] == 13
    assert data["unknown"]["keep"] is True
    assert data["agent"]["memory_external"] == {"base_url": "https://new.example"}


@pytest.mark.parametrize("key,value", [
    ("tools.bash_default_timeout_seconds", 2100),
    ("tools.mcp.playwright_max_session_clients", 65),
    ("agent.memory_external.recall", {"path": "//other.test/?secret=private"}),
    ("llm.image_input", "true"), ("lite_llm.model", "staged"),
    ("llm.api_base", "https://user:secret@site.test/"),
    ("llm.api_base", "https://site.test/private"), ("plugins", {"private": 3}),
])
def test_invalid_edits_and_unconfirmed_secret_transfer_preserve_original(config_file, key, value):
    original = config_file.read_bytes()
    with pytest.raises(ValueError) as error:
        Configuration.read(config_file).save(key, value)
    assert config_file.read_bytes() == original
    assert "private" not in str(error.value)


@pytest.mark.parametrize("key,value", [
    ("agent.max_steps", "0"), ("llm.timeout", "NaN"), ("llm.retry.initial_delay", "-1"),
    ("agent.memory_dedup_jaccard", "2.0"), ("hooks", "{}"), ("plugins", "[1]"), ("plugins", "not json"),
])
def test_invalid_edits_are_rejected_before_write(key, value):
    with pytest.raises(ValueError):
        OPTIONS[key].parse(value)


@pytest.mark.asyncio
async def test_service_changes_never_copy_old_credentials_and_lite_retry_inherits(config_file, tmp_path, monkeypatch):
    config_file.write_text(config_file.read_text("utf-8") + "auth_file: private-path\nretry: {max_retries: 5}\n",
                           encoding="utf-8")
    terminal = Dialog("advanced", choices=[
        "llm.api_base", "save", "lite_llm.api_base", "save", "lite_llm.retry.enabled", "False", "save", None,
    ], inputs=["https://example.test/v1", "private-key", "custom",
               "https://lite.example/v1", "private-lite", "small"])
    controller, _ = _panel_controller(tmp_path, monkeypatch, terminal)
    controller.config_path = config_file
    await controller.dispatch("/config")
    data = yaml.safe_load(config_file.read_text("utf-8"))
    assert data["api_key"] == "private-key" and data["model"] == "custom" and "auth_file" not in data
    assert data["lite_llm"] == {"api_base": "https://lite.example/v1", "api_key": "private-lite",
                               "model": "small", "retry": {"max_retries": 5, "enabled": False}}
    assert "private-" not in repr((terminal.choices, terminal.prompts))
    assert Config.from_yaml(config_file).lite_llm.retry.max_retries == 5


@pytest.mark.asyncio
async def test_real_secret_prompt_does_not_echo_or_record_history(tmp_path):
    output = DummyOutput()
    screen = []
    output.write = screen.append
    history = tmp_path / "history"
    with create_pipe_input() as pipe:
        terminal = TerminalInput(workspace=tmp_path, history_path=history, commands={}, input=pipe,
                                 output=output, todo_panel_formatter=lambda *_: [])
        task = asyncio.create_task(terminal.prompt_panel_text("密钥", initial="never-prefill", secret=True))
        await asyncio.sleep(0.06)
        pipe.send_text("secret-choice")
        await asyncio.sleep(0.08)
        pipe.send_text("\r")
        assert await asyncio.wait_for(task, timeout=4) == "secret-choice"
        assert "secret-choice" not in "".join(screen) and "never-prefill" not in "".join(screen)
        assert not history.exists() or not history.read_bytes()

@pytest.mark.asyncio
async def test_inherited_permission_removes_only_user_override(tmp_path, monkeypatch):
    terminal = Dialog("default_permission_mode", choices=["inherit", "cancel"])
    controller, writes = _panel_controller(tmp_path, monkeypatch, terminal)
    save_settings({"permission_mode": "plan", "verbose": True}, workspace=tmp_path)
    await controller.dispatch("/settings")
    assert load_settings(tmp_path).permission_mode == "plan"
    controller.terminal = Dialog("default_permission_mode", choices=["inherit", "save"])
    await controller.dispatch("/config")
    assert not writes and _saved_settings(tmp_path) == {"verbose": True}
    assert load_settings(tmp_path, profile={"permission_mode": "acceptEdits"}).permission_mode == "acceptEdits"


@pytest.mark.parametrize("key,value", [
    ("hooks", ["not-a-class"]), ("plugins", {"repl": {"trusted_local_code": "private"}}),
    ("plugins", {"cua": {"runtime": {"mode": "external", "enabled": True}}}),
])
def test_extension_validation_before_persistence(config_file, key, value):
    original = config_file.read_bytes()
    with pytest.raises(ValueError) as exc:
        Configuration.read(config_file).save(key, value)
    assert config_file.read_bytes() == original and "private" not in str(exc.value)
