from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import threading
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from box_agent.agent_profiles import AgentProfile, AgentRegistry
from box_agent.cli_commands import CommandController, PendingTerminalState
from box_agent.cli_settings import CLISettings
from box_agent.session_control import SessionService
from tests.test_cli_experience_process import terminal_process
from tests.test_cli_startup_attach import start_terminal
from tests.test_terminal_extensions import plugin_package


RESUME_TARGET_ID = "cli-" + "b" * 32


@contextmanager
def terminal(case, evidence, *arguments):
    import pexpect

    child = pexpect.spawn(case["base"][0], [*case["base"][1:], *arguments],
        cwd=case["cwd"], env=case["env"], encoding="utf-8", timeout=30, dimensions=(44, 240))
    with (evidence / "pty.txt").open("w") as transcript:
        child.logfile_read = transcript
        try:
            yield child
        finally:
            if child.isalive():
                child.close(force=True)
            (evidence / "http-requests.json").write_text(json.dumps(case["requests"], ensure_ascii=False, indent=2))


def prompt(child):
    child.expect("Box Agent")
    child.expect_exact("? for shortcuts")


def queue_inputs(child, messages):
    # 忙时输入出现在队列栏，确切的位置与完整内容由 /queue 提供。
    for text in messages:
        child.send(text + "\r")
        child.expect_exact("❯ " + text)
        child.expect_exact("Queued · ctrl+x ctrl+s to send now")
    child.send("/queue\r")
    for position, text in enumerate(messages, start=1):
        child.expect_exact(f'"position": {position},')
        child.expect_exact('"text": ' + json.dumps(text, ensure_ascii=False))


def latest_session_id(case):
    session_id = SessionService(case["home"] / "sessions").latest()
    assert session_id and re.fullmatch(r"cli-[0-9a-f]+", session_id)
    return session_id


def exit_terminal(child):
    import pexpect

    child.send("/exit\r")
    child.expect(pexpect.EOF)
    child.close()
    assert child.exitstatus == 0


def snapshot(case, session_id, evidence):
    service = SessionService(case["home"] / "sessions")
    log = service.open(session_id, cwd=case["workspace"])
    try:
        messages = [{**message.model_dump(mode="json"), "source": message.source}
                    for message in log.replay().messages]
        metadata = service.metadata(log)
        (evidence / "session.jsonl").write_bytes(log.path.read_bytes())
    finally:
        log.close()
    return messages, metadata


def install_traced_plugin(case, evidence):
    package = plugin_package(evidence / "plugin")
    instances = evidence / "instances.txt"
    code = (package / "plugin.py").read_text().replace(
        "from pathlib import Path", "from pathlib import Path\nfrom uuid import uuid4")
    code = code.replace('        self.resources = context.dependencies["session.resources"]',
        '        self.resources = context.dependencies["session.resources"]\n        self.instance_id = uuid4().hex')
    code = code.replace("    async def prepare(self):", f"""    def record(self, event):
        with Path({str(instances)!r}).open("a") as handle:
            handle.write(self.instance_id + ":" + event + "\\n")
    async def prepare(self):
        self.record("opened")""")
    code = code.replace("    async def close(self):", '    async def close(self):\n        self.record("closed")')
    (package / "plugin.py").write_text(code)
    installed = case["run"]("plugins", "install", str(package), input="")
    assert installed.returncode == 0, installed.stderr
    return instances


@pytest.mark.parametrize("target", ["same", "other_session", "other_workspace"])
def test_pending_state_is_bound_to_the_logical_session_and_workspace(tmp_path, monkeypatch, capsys, target):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    restored = []
    pending = PendingTerminalState("source-id", tmp_path.resolve(), ("next one", "next two"),
                                   ("reference.txt",), "unfinished", "last task", ("previous.txt",))
    workspace = tmp_path / "other" if target == "other_workspace" else tmp_path
    workspace.mkdir(exist_ok=True)
    controller = CommandController(
        session=SimpleNamespace(), workspace=workspace, settings=CLISettings(),
        terminal=SimpleNamespace(restore_draft=restored.append), renderer=None,
        config_path=tmp_path / "different-config.yaml",
        session_id="other-id" if target == "other_session" else "source-id", pending_input=pending,
    )
    if target == "same":
        assert controller.queued == ["next one", "next two"]
        assert controller.attachments == ["reference.txt"] and restored == ["unfinished"]
        retry = asyncio.run(controller.dispatch("/retry"))
        assert retry.prompt == "last task" and controller.attachments == ["previous.txt"]
        assert capsys.readouterr().out == ""
    else:
        assert controller.queued == controller.attachments == restored == []
        with pytest.raises(ValueError, match="No previous user request"):
            asyncio.run(controller.dispatch("/retry"))
        assert "cleared 2 queued messages, 1 pending attachments, and draft/retry state" in capsys.readouterr().out


@pytest.mark.parametrize("target", ["same", "other_session", "other_workspace"])
def test_fullscreen_hook_receipt_reaches_only_the_reopened_screen(tmp_path, monkeypatch, target):
    from box_agent.cli_screen import ScreenTranscript

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    config = tmp_path / "config.yaml"
    config.write_text("hooks: []\n")
    notices = []
    session = SimpleNamespace(config=SimpleNamespace(hooks=SimpleNamespace(hooks=[])),
                              turn_active=False, run_handle=SimpleNamespace(is_active=False))

    def open_controller(workspace, session_id, pending=None):
        return CommandController(
            session=session, workspace=workspace, settings=CLISettings(), renderer=None,
            terminal=SimpleNamespace(take_draft=lambda: "", restore_draft=lambda text: None),
            config_path=config, session_id=session_id, pending_input=pending, notify_pending=notices.append,
        )

    old = open_controller(tmp_path, "same-id")
    with redirect_stdout(ScreenTranscript()):
        assert asyncio.run(old.dispatch("/hooks reload")).resume == "same-id"
    workspace = tmp_path / "other" if target == "other_workspace" else tmp_path
    workspace.mkdir(exist_ok=True)
    session_id = "other-id" if target == "other_session" else "same-id"
    reopened = open_controller(workspace, session_id, old.take_pending_input())
    open_controller(workspace, session_id, reopened.take_pending_input())
    expected = "Saved 0 configured lifecycle hooks; reopening the session to activate them"
    assert notices == ([expected] if target == "same" else [])


def test_session_switch_keeps_the_current_permission_mode(start_terminal, monkeypatch):
    from box_agent import cli
    from box_agent.cli_trust import record_trust

    workspace, run = start_terminal
    other = workspace.parent / "other"
    other.mkdir()
    # 切换到未信任的工作区会先询问：预置信任记录（ui.md §5.7）
    record_trust(Path(os.environ["BOX_AGENT_HOME"]), other)
    calls = []
    original = cli.run_agent

    async def spy(*args, **kwargs):
        calls.append(kwargs["cli_options"])
        return await original(*args, **kwargs)

    monkeypatch.setattr(cli, "run_agent", spy)
    # 夹具里的终端替身没有草稿接口；待发状态的交接不是本用例的验证对象
    monkeypatch.setattr(CommandController, "take_pending_input", lambda self: PendingTerminalState(
        self.session_id, self.workspace.resolve(), (), (), "", None, ()))
    run([], ["/permissions acceptEdits", f"/workspace {other}"])
    # 启动时没有权限模式参数；切换工作区后沿用会话内切换到的模式
    assert calls[0]["permission_mode"] is None
    assert calls[1]["permission_mode"] == "acceptEdits"


@pytest.mark.parametrize(("mode", "override"), [("acceptEdits", "acceptEdits"), ("full", None)])
def test_resume_to_another_session_keeps_only_restricted_permission_modes(start_terminal, monkeypatch, mode, override):
    from box_agent import cli

    workspace, run = start_terminal
    calls = []
    original = cli.run_agent

    async def spy(*args, **kwargs):
        calls.append(kwargs["cli_options"])
        return await original(*args, **kwargs)

    monkeypatch.setattr(cli, "run_agent", spy)
    # 夹具里的终端替身没有草稿接口；待发状态的交接不是本用例的验证对象
    monkeypatch.setattr(CommandController, "take_pending_input", lambda self: PendingTerminalState(
        self.session_id, self.workspace.resolve(), (), (), "", None, ()))
    _create_session(workspace, RESUME_TARGET_ID)
    run([], [f"/permissions {mode}", f"/resume {RESUME_TARGET_ID}"])
    # 受限模式继续沿用，当前会话临时授予的 full 不覆盖目标会话。
    assert calls[0]["permission_mode"] is None
    assert calls[1]["permission_mode"] == override


def test_session_usage_accumulator_survives_a_same_session_reopen(start_terminal, monkeypatch):
    workspace, run = start_terminal
    controllers = _record_controllers(monkeypatch)
    # 夹具里的终端替身没有草稿接口；待发状态的交接不是本用例的验证对象
    monkeypatch.setattr(CommandController, "take_pending_input", lambda self: PendingTerminalState(
        self.session_id, self.workspace.resolve(), (), (), "", None, ()))

    run([], ["/hooks reload"])

    assert len(controllers) == 2
    # 同一会话重开：累计器沿用，重开前的用量不丢
    assert controllers[1].usage is controllers[0].usage
    assert controllers[1].usage.total.input_tokens == 100
    assert controllers[1].usage.last.output_tokens == 10


def test_session_usage_accumulator_resets_when_switching_to_another_session(start_terminal, monkeypatch):
    workspace, run = start_terminal
    controllers = _record_controllers(monkeypatch)
    # 夹具里的终端替身没有草稿接口；待发状态的交接不是本用例的验证对象
    monkeypatch.setattr(CommandController, "take_pending_input", lambda self: PendingTerminalState(
        self.session_id, self.workspace.resolve(), (), (), "", None, ()))
    _create_session(workspace, RESUME_TARGET_ID)

    run([], [f"/resume {RESUME_TARGET_ID}"])

    assert len(controllers) == 2
    # 切到另一个会话：累计器重建，从零开始
    assert controllers[1].usage is not controllers[0].usage
    assert controllers[1].usage.total.input_tokens == 0
    assert controllers[1].usage.last is None


def test_transcript_survives_first_reload_but_not_an_explicit_session_change(start_terminal, monkeypatch):
    from box_agent import cli

    workspace, run = start_terminal
    _create_session(workspace, RESUME_TARGET_ID)
    transcripts = []
    original = cli.run_agent

    async def spy(*args, **kwargs):
        transcripts.append(kwargs["transcript"])
        return await original(*args, **kwargs)

    monkeypatch.setattr(cli, "run_agent", spy)
    run([], ["round before reload", "/hooks reload", f"/resume {RESUME_TARGET_ID}"])
    first, reloaded, restored = transcripts
    assert any(entry.payload == "round before reload" for entry in first.entries)
    assert reloaded is first
    assert restored is not first


@pytest.mark.parametrize("command", ["/resume", "/session use", "/continue"])
def test_explicit_resume_replays_target_metrics_once_even_after_reload(start_terminal, monkeypatch, command):
    workspace, run = start_terminal
    service = SessionService(Path(os.environ["BOX_AGENT_HOME"]) / "sessions")
    log = service.open_or_create(RESUME_TARGET_ID, cwd=workspace, origin="cli").log
    try:
        log.append("user/message", {"role": "user", "content": "prior prompt"}, surface_op="append")
        log.append("turn/start", {"turn": 1})
        reply = log.append("assistant/message", {
            "turn": 1, "step": 1, "message": {"role": "assistant", "content": "prior reply"},
        }, surface_op="append")
        log.append("turn/end", {"turn": 1, "reason": "completed"})
        log.append("cli/turn-metrics", {
            "assistant_seq": reply["seq"],
            "record": dict(verb="Thought", at="09:14", duration=5, speed=53, cached=971, prompt=1000),
        }, ignorable=True)
    finally:
        log.close()

    if command == "/continue":
        monkeypatch.setattr(SessionService, "latest", lambda self, workspace: RESUME_TARGET_ID)
    else:
        command = f"{command} {RESUME_TARGET_ID}"

    _, _, output = run([], [command, "/hooks reload"])
    assert output.count("prior reply") == 1
    assert output.count("done 09:14 · 53 tok/s · Cache 97.1%") == 1


def _create_session(workspace: Path, session_id: str) -> None:
    """在当前 BOX_AGENT_HOME 下建一个可被 /resume 选中的会话。"""

    service = SessionService(Path(os.environ["BOX_AGENT_HOME"]) / "sessions")
    opened = service.open_or_create(session_id, cwd=workspace, origin="cli")
    opened.log.close()


def _record_controllers(monkeypatch):
    """记录每次重开新建的控制器，并在重开前模拟一次模型响应的用量。"""

    import box_agent.cli_commands as cli_commands

    controllers = []
    original = cli_commands.CommandController

    class Recording(original):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            controllers.append(self)
            if len(controllers) > 1:
                controllers[0].renderer.usage_reported({
                    "prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110})

    monkeypatch.setattr(cli_commands, "CommandController", Recording)
    return controllers


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY exercises native Hook reopen and active input")
@pytest.mark.parametrize("action", ["reload", "add", "remove"])
def test_real_hook_reopen_consumes_accepted_queue_once_and_keeps_busy_draft(terminal_process, tmp_path, action):
    case = terminal_process
    instances = install_traced_plugin(case, tmp_path)
    registry = case["home"] / "config" / "terminal-extensions.json"
    registry_bytes = registry.read_bytes()
    hooks = case["home"] / "hooks"
    hooks.mkdir()
    (hooks / "queue_hook.py").write_text(
        "from box_agent.hooks import BaseHook\nclass QueueHook(BaseHook):\n"
        "    async def on_tool_result(self, **event):\n"
        "        return event['content'] + '|configured', event['error']\n")
    if action == "remove":
        config = yaml.safe_load(case["config"].read_text())
        config["hooks"] = ["queue_hook.QueueHook"]
        case["config"].write_text(yaml.safe_dump(config))
    original_yaml = case["config"].read_bytes()
    first = "Initial task before " + action
    queued = ["Accepted second task " + action, "Accepted third task " + action]
    draft = "Unsubmitted draft " + action
    case["behavior"]["tool"] = {"name": "extension_echo", "id": action + "-before",
                                "arguments": {"text": action + "-before"}}
    gate = threading.Event()
    case["behavior"]["tool_gate"] = gate
    try:
        with terminal(case, tmp_path, "--agent", "original", "--permission-mode", "full") as child:
            child.expect("Box Agent")
            child.expect_exact("bypass permissions on")
            session_id = latest_session_id(case)
            child.send(first + "\r")
            child.expect("Preparing tool request")
            command = "/hooks " + action + (" queue_hook.QueueHook" if action in {"add", "remove"} else "")
            queue_inputs(child, [command, *queued])
            child.send(draft)
            child.expect_exact(draft)
            assert len(case["requests"]) == 1
            assert case["config"].read_bytes() == original_yaml
            assert len(instances.read_text().splitlines()) == 1
            log_path, = (case["home"] / "sessions").glob("*/session.jsonl")
            assert all(text not in log_path.read_text() for text in [*queued, draft])
            case["behavior"].pop("tool_gate")
            case["behavior"]["number_replies"] = True
            gate.set()
            child.expect("Box Agent")
            child.expect("Saved [0-9]+ configured lifecycle hooks")
            assert latest_session_id(case) == session_id
            child.expect_exact("Hello from fixture #3")
            child.expect_exact("Hello from fixture #4")
            child.send(" submitted\r")
            child.expect_exact("Hello from fixture #5")
            child.send("/queue\r")
            child.expect_exact("[]")
            child.expect_exact("bypass permissions on")
            case["behavior"]["tool"] = {"name": "extension_echo", "id": action + "-after",
                                        "arguments": {"text": action + "-after"}}
            child.send("Native plugin check after " + action + "\r")
            child.expect_exact("Hello from fixture #7")
            exit_terminal(child)
    finally:
        gate.set()
    messages, _ = snapshot(case, session_id, tmp_path)
    user_messages = [message["content"] for message in messages
                     if message["role"] == "user" and message["source"] == "user"]
    assert user_messages == [first, *queued, draft + " submitted", "Native plugin check after " + action]
    assert len(case["requests"]) == 7
    assert registry.read_bytes() == registry_bytes
    events = {}
    for line in instances.read_text().splitlines():
        instance, event = line.split(":")
        events.setdefault(instance, []).append(event)
    assert len(events) == 2 and all(value == ["opened", "closed"] for value in events.values())
    result = "1.0.0:" + action + "-after" + ("|configured" if action == "add" else "") + "|hook-1.0.0"
    assert result in [message["content"] for message in messages if message["role"] == "tool"]
    (tmp_path / "result.json").write_text(json.dumps({
        "session_id": session_id, "action": action, "user_messages": user_messages,
        "http_requests": len(case["requests"]), "plugin_instances": events, "native_tool_result": result,
    }, indent=2))


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY verifies attachment adoption and retry after reopen")
def test_real_reopen_retains_attachments_retry_and_policy_with_native_validation(terminal_process, tmp_path):
    case = terminal_process
    marker = "REOPEN_POLICY_RETAINED"
    AgentRegistry(case["workspace"], home=case["home"]).save(AgentProfile(
        "reopen-policy", instructions=marker, execution_profile="deep",
        auto_compact=False, compact_threshold=0.77))
    attachment = case["workspace"] / "pending-reference.txt"
    attachment.write_text("Pending file evidence")
    with terminal(case, tmp_path, "--agent", "reopen-policy", "--token-budget", "20000") as child:
        prompt(child)
        session_id = latest_session_id(case)
        child.send("Before reopen history\r")
        child.expect("Hello from fixture")
        child.send("/attach " + attachment.name + "\r")
        child.expect_exact('"' + attachment.name + '"')
        child.expect_exact("? for shortcuts")
        child.send("/hooks reload\r")
        prompt(child)
        assert latest_session_id(case) == session_id
        child.send("/files\r")
        child.expect_exact('"' + attachment.name + '"')
        child.expect_exact("? for shortcuts")
        child.send("Use pending evidence after reopen\r")
        child.expect("Hello from fixture")
        child.send("/files\r")
        child.expect_exact('"attachments": []')
        child.expect_exact("? for shortcuts")
        child.send("/hooks reload\r")
        prompt(child)
        assert latest_session_id(case) == session_id
        attachment.unlink()
        child.send("/retry\r")
        child.expect("Error: .*pending-reference.txt")
        child.expect_exact("? for shortcuts")
        assert len(case["requests"]) == 2
        attachment.write_text("File evidence revalidated before retry")
        child.send("/retry\r")
        child.expect("Hello from fixture")
        exit_terminal(child)
    messages, metadata = snapshot(case, session_id, tmp_path)
    assert len(case["requests"]) == 3
    for request in case["requests"][1:]:
        latest = next(message for message in reversed(request["messages"]) if message["role"] == "user")
        assert attachment.name in str(latest["content"])
        assert "Use pending evidence after reopen" in str(latest["content"])
        assert marker in json.dumps(request["messages"])
        assert "Investigate the relevant dependencies" in json.dumps(request["messages"])
        assert [message for message in request["messages"] if message["role"] == "system"] == [
            message for message in case["requests"][0]["messages"] if message["role"] == "system"]
    assert len([message for message in messages if message["role"] == "user" and message["source"] == "user"]) == 3
    assert metadata["agent"] == "reopen-policy" and metadata["execution_profile"] == "deep"
    assert metadata["auto_compact"] is False and metadata["compact_threshold"] == 0.77
    assert metadata["token_budget"] == 20000
    (tmp_path / "result.json").write_text(json.dumps({
        "session_id": session_id, "http_requests": len(case["requests"]), "metadata": metadata,
        "rejected_missing_attachment_without_request": True, "retry_revalidated": True,
    }, indent=2))


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY verifies explicit target changes")
@pytest.mark.parametrize("switch", ["session", "workspace"])
def test_real_explicit_target_change_clears_old_pending_input_with_notice(terminal_process, tmp_path, switch):
    case = terminal_process
    target = tmp_path / "other-workspace"
    target.mkdir()
    if switch == "workspace":
        from box_agent.cli_trust import record_trust
        record_trust(case["home"], target)
    attachment = case["workspace"] / "old-workspace-reference.txt"
    attachment.write_text("Old workspace only")
    gate = threading.Event()
    case["behavior"]["tool_gate"] = gate
    case["behavior"]["tool_path"] = attachment
    config = yaml.safe_load(case["config"].read_text())
    config["tools"]["enable_file_tools"] = True
    case["config"].write_text(yaml.safe_dump(config))
    try:
        with terminal(case, tmp_path, "--agent", "original") as child:
            prompt(child)
            old_id = latest_session_id(case)
            child.send("First task in the original workspace\r")
            child.expect("Preparing tool request")
            commands = ["/attach " + attachment.name,
                        "/session new" if switch == "session" else "/workspace " + str(target),
                        "Accepted only for the original session"]
            queue_inputs(child, commands)
            child.send("Old unsubmitted draft")
            child.expect_exact("Old unsubmitted draft")
            case["behavior"].pop("tool_gate")
            gate.set()
            child.expect("Box Agent")
            child.expect("cleared 1 queued messages, 1 pending attachments, and draft/retry state")
            new_id = latest_session_id(case)
            assert new_id != old_id
            child.expect_exact("? for shortcuts")
            assert len(case["requests"]) == 2
            child.send("/files\r")
            child.expect_exact('"attachments": []')
            child.expect_exact("? for shortcuts")
            child.send("/queue\r")
            child.expect_exact("[]")
            child.expect_exact("? for shortcuts")
            child.send("/retry\r")
            child.expect("No previous user request")
            child.expect_exact("? for shortcuts")
            case["behavior"]["tool_path"] = None
            child.send("Fresh task in the selected target\r")
            child.expect("Hello from fixture")
            exit_terminal(child)
    finally:
        gate.set()
    assert len(case["requests"]) == 3
    request = case["requests"][-1]
    assert any(message["content"] == "Fresh task in the selected target" for message in request["messages"])
    assert "First task in the original workspace" not in json.dumps(request)
    assert "Old unsubmitted draft" not in json.dumps(request)
    assert attachment.name not in json.dumps(request)
    assert "Accepted only for the original session" not in json.dumps(case["requests"])
    assert attachment.read_text() == "Old workspace only"
