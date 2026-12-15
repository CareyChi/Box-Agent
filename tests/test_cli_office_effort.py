"""共享 Office 登录的终端名称与网关实际参数。"""

import asyncio
import io
import json
import sys
from contextlib import closing

import httpx
import pytest
import yaml

from box_agent import cli, terminal_models as models
from box_agent.auth import HostedAuthRequiredError
from box_agent.session_control import SessionService
from box_agent.session_log import SessionLog
from box_agent.terminal_auth import RACCOON_API_BASE, office_auth_path, terminal_model_profile_path
from tests.test_cli_startup_attach import start_terminal
from tests.test_terminal_models import catalog_payload, make_session, request_body


@pytest.fixture
def office_login(monkeypatch):
    monkeypatch.delenv("RACCOON_PRIVATE_DEPLOYMENT", raising=False)
    auth = office_auth_path()
    auth.parent.mkdir(parents=True, exist_ok=True)
    auth.write_text('{"access_token":"fixture-office"}', encoding="utf-8")
    return auth


def full_catalog():
    payload = catalog_payload()
    first = payload["data"]["categories"][1]["models"][0]
    first["params"]["raccoon_thinking"] = {
        "supported": True, "can_disable": True, "default_level": "off",
        "display_levels": [{"value": f"level_{n}", "label": f"Other {n}"} for n in range(1, 6)],
    }
    return payload


@pytest.mark.asyncio
async def test_office_picker_uses_real_subset_and_preserves_wire_when_switching(tmp_path, office_login, monkeypatch):
    session, raw = make_session(tmp_path, model="fixture-chat-a", api_base=RACCOON_API_BASE,
                                api_key="box-agent-auth-json", auth_file=str(office_login))

    async def catalog(client):
        return models._catalog_chat_models(full_catalog())

    monkeypatch.setattr(models, "_request_model_catalog", catalog)
    try:
        assert models.uses_local_office_login(session)
        assert models.current_effort(session) == "default"
        rows = await models.gateway_model_options(session)
        preview = await models.model_picker_efforts(session, rows, enable_default_effort=True)
        names = ["low", "medium", "high", "xhigh", "max"]
        assert preview["0"] == [("default", "Provider default"), ("off", "Off"), *((v, v) for v in names)]
        assert preview["1"] == [("default", "Provider default"), ("low", "low"), ("max", "max")]
        for n, name in enumerate(names, 1):
            result = models.set_effort(session, name)
            assert result["effort"] == models.current_effort(session) == name
            assert [row["id"] for row in models.effort_options(session) if row["selected"]] == [name]
            assert request_body(session)["extra_body"] == {"raccoon_thinking_level": f"level_{n}"}
        with pytest.raises(ValueError, match="unavailable"):
            await models.prepare_model_selection(session, "fixture-chat-b", effort="xhigh", effort_explicit=True)
        assert models.current_effort(session) == "max"
        transition = models.set_model(session, "fixture-chat-b")
        assert transition["effort"] == "max" and not transition["effort_reset"]
        assert request_body(session)["extra_body"] == {"raccoon_thinking_level": "level_5"}
        assert cli._apply_startup_effort(session, "level_1")
        assert models.current_effort(session) == "low"
        assert not cli._apply_startup_effort(session, "medium")
        models.set_effort(session, "default")
        assert models.current_effort(session) == "default"
    finally:
        await raw.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [False, True])
async def test_office_picker_initial_focus_is_local_to_the_model(tmp_path, office_login, monkeypatch, enabled):
    from prompt_toolkit.input import create_pipe_input

    from box_agent.cli_settings import CLISettings
    from tests.test_cli_commands import _panel_controller, _saved_settings
    from tests.test_cli_selector import focused, make_terminal, record_effort_frames, record_frames, wait_for_frame
    from tests.test_terminal_models import raccoon_profile

    payload = full_catalog()
    for row, levels in zip(payload["data"]["categories"][1]["models"], [(1, 3, 5), (1, 2, 4, 5)]):
        row["params"]["raccoon_thinking"]["display_levels"] = [
            {"value": f"level_{n}", "label": f"Other {n}"} for n in levels
        ]

    async def catalog(client):
        return models._catalog_chat_models(payload)

    monkeypatch.setattr(models, "_request_model_catalog", catalog)
    model_frames = record_frames(monkeypatch)
    effort_frames = record_effort_frames(monkeypatch)
    with create_pipe_input() as pipe:
        controller, writes = _panel_controller(tmp_path, monkeypatch, make_terminal(tmp_path, pipe, columns=100))
        session, raw = make_session(tmp_path / "state", model="fixture-chat-a", api_base=RACCOON_API_BASE,
                                    api_key="box-agent-auth-json", auth_file=str(office_login))
        controller.session = session
        controller.settings = CLISettings(enable_default_effort=enabled)
        try:
            # 带本地档案的网关当前行，在切到 B 后并不再附带档案号。
            profile = raccoon_profile("local", office_login)
            profile["defaultModel"] = "fixture-chat-a"
            registry = terminal_model_profile_path()
            registry.parent.mkdir(parents=True, exist_ok=True)
            registry.write_text(json.dumps({"version": 1, "profiles": {"local": profile}}))
            models.set_model(session, "fixture-chat-a", profile_revision="local")
            pending = asyncio.create_task(controller.dispatch("/effort"))
            await wait_for_frame(effort_frames, lambda frame: focused(frame, "high"))
            assert ("Provider default" in effort_frames[-1]) is enabled
            assert not writes
            pipe.send_text("\x1b[D\r")
            await asyncio.wait_for(pending, 3)
            assert _saved_settings(tmp_path)["effort"] == "low"

            # A 已保存的 low 在 B 也可用，但 B 首次选中应落在自己的中间偏高档。
            pending = asyncio.create_task(controller.dispatch("/model"))
            await wait_for_frame(model_frames, lambda frame: focused(frame, "low"))
            pipe.send_text("\x1b[B")
            await wait_for_frame(model_frames, lambda frame: focused(frame, "xhigh"))
            assert ("Provider default" in model_frames[-1]) is enabled
            assert models.current_effort(session) == "low"
            pipe.send_text("\r")
            await asyncio.wait_for(pending, 3)
            assert _saved_settings(tmp_path)["effort"] == writes[-1]["effort"] == "xhigh"
            assert _saved_settings(tmp_path)["model"] == "fixture-chat-b"
            assert request_body(session)["extra_body"] == {"raccoon_thinking_level": "level_4"}

            # 切回 A 恢复 A 的明确选择；s 不覆盖刚保存的 B。
            model_frames.clear()
            pending = asyncio.create_task(controller.dispatch("/model"))
            await wait_for_frame(model_frames, lambda frame: focused(frame, "xhigh"))
            pipe.send_text("\x1b[A")
            await wait_for_frame(model_frames, lambda frame: focused(frame, "low"))
            pipe.send_text("s")
            await asyncio.wait_for(pending, 3)
            assert writes[-1]["effort"] == "low" and _saved_settings(tmp_path)["effort"] == "xhigh"
            assert request_body(session)["extra_body"] == {"raccoon_thinking_level": "level_1"}
        finally:
            await raw.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("route", [
    "api-key", "explicit-token", "copy", "missing", "expired", "invalid-encoding", "private", "alternate",
])
async def test_non_office_routes_keep_original_catalog(tmp_path, office_login, monkeypatch, route):
    auth_file = office_login
    if route == "copy":
        auth_file = tmp_path / "copy.json"
        auth_file.write_bytes(office_login.read_bytes())
    if route == "missing":
        office_login.write_text("{}", encoding="utf-8")
        monkeypatch.setenv("RACCOON_ACCESS_TOKEN", "fixture-env")
    if route == "expired":
        office_login.write_text('{"access_token":"fixture.eyJleHAiOjF9.test"}', encoding="utf-8")
    if route == "invalid-encoding":
        office_login.write_bytes(b"\xff")
    if route == "private":
        monkeypatch.setenv("RACCOON_PRIVATE_DEPLOYMENT", "true")
    session, raw = make_session(
        tmp_path, model="fixture-chat-a", auth_file=str(auth_file),
        api_base="https://gateway.example.com" if route == "alternate" else RACCOON_API_BASE,
        api_key="fixture-key" if route == "api-key" else "box-agent-auth-json",
    )
    if route == "explicit-token":
        raw.auth_token = raw._client.auth_token = "fixture-explicit"
    try:
        assert not models.uses_local_office_login(session)
        models._apply_catalog_capabilities(raw, models._catalog_chat_models(catalog_payload()))
        assert [(v["id"], v["label"]) for v in models.effort_options(session)] == [
            ("level_1", "Minimal"), ("level_5", "Deep"),
        ]
        with pytest.raises(ValueError, match="unavailable"):
            models.set_effort(session, "max")
        models.set_effort(session, "level_5")
        assert models.current_effort(session) == "level_5"
    finally:
        await raw.aclose()


@pytest.mark.asyncio
async def test_direct_effort_command_resolves_once_and_stores_only_public_names(tmp_path, office_login, monkeypatch):
    from tests.test_cli_commands import _controller
    from types import SimpleNamespace

    session, raw = make_session(tmp_path, model="fixture-chat-a", api_base=RACCOON_API_BASE,
                                api_key="box-agent-auth-json", auth_file=str(office_login))
    requests = []

    async def catalog(client):
        requests.append(client.model)
        return models._catalog_chat_models(full_catalog())

    monkeypatch.setattr(models, "_request_model_catalog", catalog)
    controller, writes = _controller(tmp_path)
    controller.session = session
    controller.terminal = SimpleNamespace(input_mode="legacy")
    try:
        await controller.dispatch("/effort xhigh")
        assert writes[-1] == {"effort": "xhigh"}
        assert request_body(session)["extra_body"] == {"raccoon_thinking_level": "level_4"}
        await controller.dispatch("/effort level_2")
        assert controller.settings.effort == "medium"
        assert controller.choices("/effort") == ["off", "low", "medium", "high", "xhigh", "max"]
        assert requests == ["fixture-chat-a"]
    finally:
        await raw.aclose()


@pytest.fixture
def office_cli(start_terminal, office_login, tmp_path, monkeypatch):
    workspace, _ = start_terminal
    config = tmp_path / "state" / "config.yaml"
    contents = yaml.safe_load(config.read_text(encoding="utf-8"))
    contents.update(api_base=RACCOON_API_BASE, auth_file=str(office_login), api_key="box-agent-auth-json",
                    model="fixture-chat-a")
    config.write_text(yaml.safe_dump(contents), encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    return ["box-agent", "--config", str(config), "--workspace", str(workspace), "--no-verify-api",
            "--no-sandbox", "--output-format", "json", "-p", "Check effort"]


def completion(request):
    body = json.loads(request.content)
    chunk = {"id": "fixture", "object": "chat.completion.chunk", "created": 1,
             "model": body.get("model", "fixture-chat-a"),
             "choices": [{"index": 0, "delta": {"content": "Verified."}, "finish_reason": "stop"}]}
    return httpx.Response(200, request=request, headers={"content-type": "text/event-stream"},
                          content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")


@pytest.mark.parametrize("arguments,wire", [
    (["--effort", "xhigh"], "level_4"),
    (["--model", "fixture-chat-b", "--effort", "max"], "level_5"),
])
def test_headless_effort_resolves_catalog_only_model_on_first_call(
        office_cli, monkeypatch, capsys, arguments, wire):
    calls = []

    async def respond(client, request, **kwargs):
        assert request.headers["authorization"] == "Bearer fixture-office"
        calls.append((request.method, request.url.path))
        if request.method == "GET":
            return httpx.Response(200, json=full_catalog(), request=request)
        body = json.loads(request.content)
        assert body["raccoon_thinking_level"] == wire
        assert "extra_body" not in body and "reasoning_effort" not in body
        return completion(request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    monkeypatch.setattr(sys, "argv", [*office_cli, *arguments])
    result = cli.main()
    captured = capsys.readouterr()
    assert result == 0, captured
    assert json.loads(captured.out)["final_content"].strip() == "Verified."
    assert calls == [("GET", "/api/web/llm/v2/model_catalog"), ("POST", "/api/web/llm/v2/chat/completions")]


@pytest.mark.parametrize("name,effort,wire,entry", [
    ("MiniMax-M4", "low", "level_1", "-p"),
    ("minimax-m4", "high", "level_3", "--task"),
    ("MiniMax-M4", None, "level_3", "-p"),
    ("sn-minimax-m4-p", "level_3", "level_3", "-p"),
])
def test_headless_office_public_model_and_effort_reach_native_request(
        office_cli, monkeypatch, capsys, name, effort, wire, entry):
    payload = full_catalog()
    first, second, _ = payload["data"]["categories"][1]["models"]
    first.update(model_name="sn-minimax-m4-p", display_name="MiniMax-M4")
    # 另一个模型的显示名恰好等于第一项的 ID，不能覆盖显式 ID。
    second["display_name"] = first["model_name"]
    calls = []

    async def respond(client, request, **kwargs):
        calls.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json=payload, request=request)
        body = json.loads(request.content)
        assert body["model"] == "sn-minimax-m4-p"
        assert body["raccoon_thinking_level"] == wire
        assert "reasoning_effort" not in body
        return completion(request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    args = [*office_cli[:-2], entry, "Check model", "--model", name]
    if effort is not None:
        args += ["--effort", effort]
    monkeypatch.setattr(sys, "argv", args)
    result = cli.main()
    captured = capsys.readouterr()
    assert result == 0, captured
    assert json.loads(captured.out)["final_content"].strip() == "Verified."
    assert calls == ["GET", "POST"]


def _save_office_profile(auth, model):
    profile = {"profileId": "Office", "profileRevision": "office", "provider": "openai",
               "apiBase": RACCOON_API_BASE, "authFile": str(auth), "apiKey": "box-agent-auth-json",
               "defaultModel": model, "contextWindow": 1000000}
    path = terminal_model_profile_path()
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps({"version": 1, "profiles": {"office": profile}}), encoding="utf-8")


@pytest.mark.parametrize("profile", [True, False])
def test_explicit_public_name_is_resolved_even_when_yaml_uses_the_same_name(
        office_cli, office_login, tmp_path, monkeypatch, capsys, profile):
    payload = full_catalog()
    first = payload["data"]["categories"][1]["models"][0]
    first.update(model_name="sn-minimax-m4-p", description="MiniMax-M4")
    config = tmp_path / "state" / "config.yaml"
    contents = yaml.safe_load(config.read_text(encoding="utf-8"))
    contents["model"] = "MiniMax-M4"
    config.write_text(yaml.safe_dump(contents), encoding="utf-8")
    args = [*office_cli, "--model", "MiniMax-M4", "--effort", "high"]
    if profile:
        _save_office_profile(office_login, first["model_name"])
        args += ["--model-profile", "office"]
    calls = []

    async def respond(client, request, **kwargs):
        calls.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json=payload, request=request)
        body = json.loads(request.content)
        assert body["model"] == first["model_name"]
        assert body["raccoon_thinking_level"] == "level_3"
        return completion(request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    monkeypatch.setattr(sys, "argv", args)
    result = cli.main()
    captured = capsys.readouterr()
    assert result == 0 and calls == ["GET", "POST"], captured


@pytest.mark.parametrize("model,success", [
    ("fixture-chat-a", True), ("sn-minimax-m4-p", True), ("MiniMax-M4", False),
])
def test_headless_office_catalog_failure_does_not_block_known_ids_or_forward_a_public_name(
        office_cli, office_login, monkeypatch, capsys, model, success):
    _save_office_profile(office_login, "fixture-chat-a")
    calls = []

    async def respond(client, request, **kwargs):
        calls.append(request.method)
        if request.method == "GET":
            raise httpx.ReadTimeout("offline", request=request)
        assert json.loads(request.content)["model"] == model
        return completion(request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    monkeypatch.setattr(sys, "argv", [*office_cli, "--model", model])
    result = cli.main()
    captured = capsys.readouterr()
    if success:
        assert result == 0 and calls.count("POST") == 1 and calls.count("GET") <= 1, captured
    else:
        assert result != 0 and calls == ["GET"], captured


def test_headless_office_ambiguous_catalog_name_rejected_before_chat(
        office_cli, monkeypatch, capsys):
    payload = full_catalog()
    first, second, _ = payload["data"]["categories"][1]["models"]
    second["description"] = first["description"].lower()
    calls = []

    async def respond(client, request, **kwargs):
        calls.append(request.method)
        return httpx.Response(200, json=payload, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    monkeypatch.setattr(sys, "argv", [*office_cli, "--model", first["description"]])
    result = cli.main()
    captured = capsys.readouterr()
    assert result != 0 and calls == ["GET"], captured
    assert "ambiguous" in captured.out.lower() + captured.err.lower()


@pytest.mark.parametrize("enabled,entry,effort,wire", [
    (False, "-p", None, "level_3"),
    (True, "--task", None, "level_3"),
    (True, "stream-json", None, "level_3"),
    (False, "-p", "default", "level_3"),
    (True, "stream-json", "invalid", "level_3"),
    (False, "--task", "off", "off"),
    (True, "-p", "medium", "level_2"),
])
def test_headless_office_effort_is_only_selected_by_this_call(
        office_cli, start_terminal, tmp_path, monkeypatch, capsys, enabled, entry, effort, wire):
    workspace, _ = start_terminal
    saved = tmp_path / "state" / "settings.json"
    settings = {"effort": "low", "enable_default_effort": enabled}
    saved.write_text(json.dumps(settings), encoding="utf-8")
    sessions = SessionService()
    with closing(SessionLog.create(sessions.root, session_id="saved-effort", cwd=workspace)) as log:
        sessions.record_metadata(log, {"effort": "xhigh"})
    requests = []

    async def respond(client, request, **kwargs):
        if request.method == "GET":
            return httpx.Response(200, json=full_catalog(), request=request)
        requests.append(json.loads(request.content))
        return completion(request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    args = [*office_cli[:-4], "--resume", "saved-effort"]
    if entry == "stream-json":
        args += ["-p", "--input-format", entry, "--output-format", entry]
        line = json.dumps({"type": "user", "message": {"role": "user", "content": "Check effort"}})
        monkeypatch.setattr(sys, "stdin", io.StringIO(f"{line}\n{line}\n"))
    else:
        args += [entry, "Check effort", "--output-format", "json"]
    if effort is not None:
        args += ["--effort", effort]
    monkeypatch.setattr(sys, "argv", args)
    assert cli.main() == 0, capsys.readouterr()
    assert len(requests) == (2 if entry == "stream-json" else 1)
    for body in requests:
        assert "reasoning_effort" not in body
        assert body["raccoon_thinking_level"] == wire
    assert json.loads(saved.read_text(encoding="utf-8")) == settings
    if effort in (None, "default", "invalid"):
        with closing(sessions.open("saved-effort")) as log:
            assert sessions.metadata(log)["effort"] == "xhigh"


@pytest.mark.parametrize("model,arguments,expected", [
    ("kimi-k3", [], {"reasoning_effort": "high"}),
    ("kimi-k3", ["--deep-think"], {"reasoning_effort": "max"}),
    ("qwen3-max", [], {}),
])
def test_headless_native_default_uses_effective_grades_not_switches(
        start_terminal, tmp_path, monkeypatch, capsys, model, arguments, expected):
    workspace, _ = start_terminal
    config = tmp_path / "state" / "config.yaml"
    (tmp_path / "state" / "settings.json").write_text('{"effort":"low"}', encoding="utf-8")
    requests = []

    async def respond(client, request, **kwargs):
        requests.append(json.loads(request.content))
        return completion(request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    monkeypatch.setattr(sys, "argv", [
        "box-agent", "--config", str(config), "--workspace", str(workspace), "--no-verify-api",
        "--no-sandbox", "--model", model, "-p", "Check effort", *arguments,
    ])
    assert cli.main() == 0, capsys.readouterr()
    body, = requests
    keys = {"reasoning_effort", "raccoon_thinking_level", "thinking", "enable_thinking"}
    assert {key: body[key] for key in keys if key in body} == expected


def test_headless_profile_uses_live_catalog_for_warning_and_first_request(
        office_cli, office_login, monkeypatch, capsys):
    _save_office_profile(office_login, "fixture-chat-a")
    registry = terminal_model_profile_path()
    contents = json.loads(registry.read_text(encoding="utf-8"))
    contents["profiles"]["office"]["raccoonThinkingModels"] = {
        "fixture-chat-a": full_catalog()["data"]["categories"][1]["models"][0]["params"]["raccoon_thinking"],
    }
    registry.write_text(json.dumps(contents), encoding="utf-8")
    calls = []

    async def respond(client, request, **kwargs):
        calls.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json=catalog_payload(), request=request)
        assert json.loads(request.content)["raccoon_thinking_level"] == "level_5"
        return completion(request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    monkeypatch.setattr(sys, "argv", [*office_cli, "--model-profile", "office", "--effort", "high"])
    assert cli.main() == 0, capsys.readouterr()
    warning = capsys.readouterr().err
    assert "Supported efforts: low, max." in warning and "Using default effort: max" in warning
    assert calls == ["GET", "POST"]


@pytest.mark.parametrize("levels,can_disable,requested,wire,supported", [
    ((1, 3, 5), True, "medium", "level_3", "off, low, high, max"),
    ((1, 2, 4, 5), True, "high", "level_4", "off, low, medium, xhigh, max"),
    ((1, 2, 4, 5), True, "unexpected\n\x1b[31m", "level_4", "off, low, medium, xhigh, max"),
    ((1, 5), False, "off", "level_5", "low, max"),
    ((1,), True, "", "level_1", "off, low"),
    ((), True, "max", None, "off"),
])
def test_headless_invalid_effort_warns_before_chat_and_uses_model_middle(
        office_cli, tmp_path, monkeypatch, capsys, levels, can_disable, requested, wire, supported):
    payload = full_catalog()
    item = payload["data"]["categories"][1]["models"][0]
    item.update(model_name="sn-demo", display_name="Demo")
    item["params"]["raccoon_thinking"] = {
        "supported": bool(levels), "can_disable": can_disable, "default_level": "off" if can_disable else "level_1",
        "display_levels": [{"value": f"level_{n}", "label": f"Other {n}"} for n in levels],
    }
    seen = []
    saved = tmp_path / "state" / "settings.json"
    saved.write_text('{"effort":"low"}', encoding="utf-8")

    async def respond(client, request, **kwargs):
        if request.method == "GET":
            return httpx.Response(200, json=payload, request=request)
        captured = capsys.readouterr()
        seen.append((captured.err, json.loads(request.content)))
        return completion(request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    monkeypatch.setattr(sys, "argv", [*office_cli, "--model", "Demo", "--effort", requested])
    assert cli.main() == 0, capsys.readouterr()
    captured = capsys.readouterr()
    assert json.loads(captured.out)["final_content"].strip() == "Verified."
    (warning, body), = seen
    assert warning.count("Unsupported effort") == 1 and "Unsupported effort" not in captured.err
    assert repr(requested) in warning and "Supported efforts: " + supported + "." in warning
    assert "" not in warning
    actual = {"level_1": "low", "level_3": "high", "level_4": "xhigh", "level_5": "max", None: "service default"}
    assert "Using default effort: " + actual[wire] in warning
    assert body["model"] == "sn-demo" and body.get("raccoon_thinking_level") == wire
    assert "reasoning_effort" not in body
    assert json.loads(saved.read_text(encoding="utf-8")) == {"effort": "low"}


@pytest.mark.asyncio
async def test_default_effort_tracks_the_active_model_without_pinning_its_middle(tmp_path, office_login, monkeypatch):
    session, raw = make_session(tmp_path, model="fixture-chat-a", api_base=RACCOON_API_BASE,
                                api_key="box-agent-auth-json", auth_file=str(office_login))

    async def catalog(client):
        return models._catalog_chat_models(full_catalog())

    monkeypatch.setattr(models, "_request_model_catalog", catalog)
    try:
        await models.gateway_model_options(session)
        models.set_effort(session, "off")
        models.set_effort(session, "default")
        assert request_body(session)["extra_body"] == {"raccoon_thinking_level": "level_3"}
        prepared = await models.prepare_model_selection(session, "fixture-chat-b")
        assert prepared.commit()["effort"] == "default"
        assert request_body(session)["extra_body"] == {"raccoon_thinking_level": "level_5"}
        assert models.set_model(session, "fixture-chat-a")["effort"] == "default"
        assert request_body(session)["extra_body"] == {"raccoon_thinking_level": "level_3"}
        assert models.current_effort(session) == "default"
        models.set_effort(session, "off")
        assert request_body(session)["extra_body"] == {"raccoon_thinking_level": "off"}
    finally:
        await raw.aclose()


@pytest.mark.parametrize("effort,expected", [(None, "level_3"), ("xhigh", "level_4")])
def test_headless_gateway_default_uses_default_chat_row_without_forcing_model(
        office_cli, monkeypatch, capsys, effort, expected):
    requests = []

    async def respond(client, request, **kwargs):
        if request.method == "GET":
            return httpx.Response(200, json=full_catalog(), request=request)
        requests.append(json.loads(request.content))
        return completion(request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    args = [*office_cli, "--model", ""]
    if effort is not None:
        args += ["--effort", effort]
    monkeypatch.setattr(sys, "argv", args)
    code = cli.main()
    captured = capsys.readouterr()
    assert code == 0, captured.out
    assert "Unsupported effort" not in captured.err
    body, = requests
    assert "model" not in body, body.get("model")
    assert body["raccoon_thinking_level"] == expected


@pytest.mark.parametrize("failure", ["missing-model", "missing-grades", "malformed-grades"])
@pytest.mark.parametrize("explicit", [False, True])
def test_headless_office_unknown_capabilities_do_not_claim_an_effort_is_unsupported(
        office_cli, monkeypatch, capsys, failure, explicit):
    payload = full_catalog()
    first = payload["data"]["categories"][1]["models"][0]
    if failure != "missing-model":
        first["model_name"] = "sn-fixture"
        if failure == "missing-grades":
            first["params"] = {}
        else:
            first["params"]["raccoon_thinking"]["display_levels"] = [{"value": "unknown"}]
    calls = []

    async def respond(client, request, **kwargs):
        calls.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json=payload, request=request)
        assert "raccoon_thinking_level" not in json.loads(request.content)
        return completion(request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    args = [*office_cli, "--model", "sn-fixture"]
    if explicit:
        args += ["--effort", "high"]
    monkeypatch.setattr(sys, "argv", args)
    code = cli.main()
    captured = capsys.readouterr()
    assert "Unsupported effort" not in captured.err
    if explicit:
        assert code != 0 and calls == ["GET"], captured
        assert "Cannot verify effort" in captured.err + captured.out
    else:
        assert code == 0 and calls == ["GET", "POST"], captured
        assert json.loads(captured.out)["final_content"].strip() == "Verified."


@pytest.mark.parametrize("failure", ["timeout", "invalid-json"])
@pytest.mark.parametrize("explicit", [False, True])
def test_headless_catalog_error_rejects_only_explicit_effort(
        office_cli, start_terminal, tmp_path, monkeypatch, capsys, failure, explicit):
    workspace, _ = start_terminal
    saved = tmp_path / "state" / "settings.json"
    saved.write_text('{"effort":"low"}', encoding="utf-8")
    sessions = SessionService()
    with closing(SessionLog.create(sessions.root, session_id="restore-office", cwd=workspace)) as log:
        session_settings = {"effort": "xhigh"}
        if failure == "invalid-json":
            session_settings["model"] = "fixture-chat-a"
        sessions.record_metadata(log, session_settings)
    calls = []

    async def respond(client, request, **kwargs):
        calls.append(request.method)
        if request.method == "GET":
            if failure == "timeout":
                raise httpx.ReadTimeout("fixture", request=request)
            return httpx.Response(200, content=b"{", request=request)
        assert "raccoon_thinking_level" not in json.loads(request.content)
        return completion(request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    args = [*office_cli, "--resume", "restore-office"]
    if explicit:
        args += ["--effort", "max"]
    monkeypatch.setattr(sys, "argv", args)
    code = cli.main()
    captured = capsys.readouterr()
    if explicit:
        assert code != 0 and calls == ["GET"], captured
    else:
        assert code == 0 and calls == ["GET", "POST"], captured
        assert json.loads(captured.out)["final_content"].strip() == "Verified."
        assert "using provider default for the saved effort" not in captured.err
    assert json.loads(saved.read_text(encoding="utf-8")) == {"effort": "low"}
    with closing(sessions.open("restore-office")) as log:
        assert sessions.metadata(log)["effort"] == "xhigh"


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", [
    {"access_token": "second"}, {"refresh_token": "second"}, {"office_identity": "second"},
])
async def test_replaced_login_drops_catalog_and_capabilities_and_reloads_on_demand(
        tmp_path, office_login, monkeypatch, changed):
    session, raw = make_session(tmp_path, model="fixture-chat-a", api_base=RACCOON_API_BASE,
                                api_key="box-agent-auth-json", auth_file=str(office_login))
    replies = [full_catalog(), catalog_payload()]
    replies[1]["data"]["categories"][1]["models"] = replies[1]["data"]["categories"][1]["models"][:1]

    async def catalog(client):
        return models._catalog_chat_models(replies.pop(0))

    monkeypatch.setattr(models, "_request_model_catalog", catalog)
    try:
        await models.gateway_model_options(session)
        models.set_effort(session, "xhigh")
        assert models.model_completion_ids(session.config, session) == ["fixture-chat-a", "fixture-chat-b"]
        office_login.write_text(json.dumps({"access_token": "fixture-office", **changed}), encoding="utf-8")
        assert models.model_completion_ids(session.config, session) == []
        assert models.effort_options(session) == []
        assert "extra_body" not in request_body(session)
        await models.ensure_effort_catalog(session)
        assert models.model_completion_ids(session.config, session) == ["fixture-chat-a"]
        assert [item["id"] for item in models.effort_options(session)] == ["low", "max"]
        assert models.current_effort(session) == "default"
        assert request_body(session).get("extra_body", {}).get("raccoon_thinking_level") != "level_4"
        assert "fixture-chat-b" not in models._client(session)._client.raccoon_thinking_models
        with pytest.raises(ValueError, match="unavailable"):
            models.set_effort(session, "xhigh")
        await models.ensure_effort_catalog(session)
        assert not replies
    finally:
        await raw.aclose()


@pytest.mark.asyncio
async def test_catalog_rejects_response_after_account_changed_in_flight(tmp_path, office_login, monkeypatch):
    session, raw = make_session(tmp_path, model="fixture-chat-a", api_base=RACCOON_API_BASE,
                                api_key="box-agent-auth-json", auth_file=str(office_login))

    async def catalog(client):
        office_login.write_text('{"access_token":"another-login"}', encoding="utf-8")
        return models._catalog_chat_models(full_catalog())

    monkeypatch.setattr(models, "_request_model_catalog", catalog)
    try:
        models._apply_catalog_capabilities(raw, models._catalog_chat_models(full_catalog()))
        assert models.effort_options(session)
        with pytest.raises(HostedAuthRequiredError):
            await models.gateway_model_options(session)
        assert raw._client.raccoon_thinking_models == {}
        assert models.model_completion_ids(session.config, session) == []
    finally:
        await raw.aclose()


@pytest.mark.asyncio
async def test_catalog_accepts_a_verified_native_token_rotation(tmp_path, office_login, monkeypatch):
    session, raw = make_session(tmp_path, model="fixture-chat-a", api_base=RACCOON_API_BASE,
                                api_key="box-agent-auth-json", auth_file=str(office_login))
    office_login.write_text('{"access_token":"fixture.eyJleHAiOjF9.test","refresh_token":"fixture-refresh"}',
                            encoding="utf-8")
    methods = []

    async def respond(client, request, **kwargs):
        methods.append(request.method)
        if request.method == "POST":
            assert request.url.path == "/api/web/auth/v1/refresh"
            return httpx.Response(200, json={"data": {"access_token": "fixture.eyJleHAiOjk5OTk5OTk5OTl9.test"}},
                                  request=request)
        return httpx.Response(200, json=full_catalog(), request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    try:
        await models.gateway_model_options(session)
        assert methods == ["POST", "GET"]
        assert models.model_completion_ids(session.config, session) == ["fixture-chat-a", "fixture-chat-b"]
        assert models.cached_model_catalog(raw)[0]["is_default"]
    finally:
        await raw.aclose()
