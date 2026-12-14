"""共享 Office 登录的终端名称与网关实际参数。"""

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
from box_agent.terminal_auth import RACCOON_API_BASE, office_auth_path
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
        preview = await models.model_picker_efforts(session, rows)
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
    chunk = {"id": "fixture", "object": "chat.completion.chunk", "created": 1, "model": body["model"],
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


@pytest.mark.parametrize("failure", ["timeout", "invalid-json"])
@pytest.mark.parametrize("explicit", [False, True])
def test_catalog_error_only_downgrades_saved_effort(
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
        assert "using provider default" in captured.err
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
