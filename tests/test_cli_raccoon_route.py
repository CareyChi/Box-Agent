"""终端的 Raccoon 自动路由开关：用模拟目录核对选择、探测与实际请求。"""

import json
import sys
from contextlib import closing
from unittest.mock import AsyncMock

import httpx
import pytest

from box_agent import cli, terminal_models as models
from box_agent.cli_settings import load_settings
from box_agent.session_control import SessionService
from box_agent.session_log import SessionLog
from box_agent.terminal_auth import RACCOON_API_BASE
from tests.test_cli_commands import _PanelTerminal, _panel_controller
from tests.test_cli_office_effort import _save_office_profile, completion, full_catalog, office_cli, office_login
from tests.test_cli_startup_attach import start_terminal
from tests.test_terminal_models import make_session


def route_catalog():
    payload = full_catalog()
    chat = payload["data"]["categories"][1]
    first, second, _ = chat["models"]
    first.update(display_name="Team-rACCOOn-Pro")
    second.update(model_name="sn-preRaCcOoN-post", display_name="Router")
    chat["models"].append({"model_name": "sn-real", "display_name": "Real Engine"})
    return payload


@pytest.mark.asyncio
@pytest.mark.parametrize("current", ["fixture-chat-a", "sn-preRaCcOoN-post", "retired-RACCOON", ""])
async def test_toggle_filters_picker_completion_and_rejects_switch_without_mutating_session(
        tmp_path, office_login, monkeypatch, current):
    terminal = _PanelTerminal([(1, "enable_raccoon_auto_route"), None])
    terminal.choose_model = AsyncMock(return_value=None)
    controller, writes = _panel_controller(tmp_path, monkeypatch, terminal)
    session, raw = make_session(tmp_path / "state", model=current, api_base=RACCOON_API_BASE,
                                api_key="box-agent-auth-json", auth_file=str(office_login))
    controller.session = session
    session._terminal_settings = controller.settings
    catalog = models._catalog_chat_models(route_catalog())
    monkeypatch.setattr(models, "_request_model_catalog", AsyncMock(return_value=catalog))
    try:
        await controller._change_config("model")
        assert terminal.choose_model.await_args.args[1] == [("0", "Real Engine - sn-real")]
        assert terminal.choose_model.await_args.kwargs["current"] is None
        assert controller.choices("/model") == ["sn-real"]
        for command in ("/model fixture-chat-a", "/config set model sn-preRaCcOoN-post"):
            with pytest.raises(ValueError, match="enable_raccoon_auto_route"):
                await controller.dispatch(command)
        assert not writes and session.config.llm.model == current
        assert models.cached_model_catalog(raw) == catalog and len(catalog) == 3
        await controller.dispatch("/config")
        assert ("enable_raccoon_auto_route", "启用Raccoon自动路由模型(低性价比)  on") in terminal.panels[-1][1][1].values
        assert load_settings(tmp_path).enable_raccoon_auto_route
        assert controller.choices("/model") == ["fixture-chat-a", "sn-preRaCcOoN-post", "sn-real"]
        await controller.dispatch("/model fixture-chat-a")
        await controller.dispatch("/config set enable_raccoon_auto_route false")
        assert not load_settings(tmp_path).enable_raccoon_auto_route
        assert session.config.llm.model == "fixture-chat-a"
        with pytest.raises(ValueError, match="enable_raccoon_auto_route"):
            await cli._run_session_turn(session, user_message="do not send", session_id="session-1")
        await controller.dispatch("/model sn-real")
        assert not models.raccoon_model_blocked(session)
    finally:
        await raw.aclose()


@pytest.mark.parametrize("arguments", [
    ["--model", "Team-Raccoon-Pro"], ["--model", "fixture-chat-a"], ["--model", "sn-preRaCcOoN-post"],
    ["--model", "Router"], ["--model", ""], ["--model", "", "--deep-think"], [],
    ["--model-profile", "office"], ["--resume", "old-session"],
])
def test_headless_rejects_hidden_model_before_probe_or_inference(
        office_cli, office_login, start_terminal, monkeypatch, capsys, arguments):
    workspace, _ = start_terminal
    if "--model-profile" in arguments:
        _save_office_profile(office_login, "fixture-chat-a")
    if "--resume" in arguments:
        sessions = SessionService()
        with closing(SessionLog.create(sessions.root, session_id="old-session", cwd=workspace)) as log:
            sessions.record_metadata(log, {"model": "fixture-chat-a", "enable_raccoon_auto_route": True})

    async def respond(client, request, **kwargs):
        assert request.method == "GET" and request.url.path.endswith("/model_catalog")
        return httpx.Response(200, json=route_catalog(), request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    monkeypatch.setattr(cli, "_probe_llm_api", AsyncMock(side_effect=AssertionError("unexpected probe")))
    monkeypatch.setattr(sys, "argv", [*(arg for arg in office_cli if arg != "--no-verify-api"), *arguments])
    code = cli.main()
    captured = capsys.readouterr()
    assert code == 1 and "enable_raccoon_auto_route true" in captured.err, captured
    assert "enable_raccoon_auto_route true" in json.loads(captured.out)["error"]
    cli._probe_llm_api.assert_not_awaited()


@pytest.mark.parametrize("enabled,model,wire", [
    (True, "Team-Raccoon-Pro", "fixture-chat-a"), (True, "Router", "sn-preRaCcOoN-post"),
    (False, "Real Engine", "sn-real"),
])
def test_native_setting_controls_headless_alias_without_rewriting_config(
        office_cli, start_terminal, tmp_path, monkeypatch, capsys, enabled, model, wire):
    workspace, _ = start_terminal
    monkeypatch.setattr(sys, "argv", ["box-agent", "--workspace", str(workspace), "settings", "set",
                                     "enable_raccoon_auto_route", str(enabled).lower()])
    assert cli.main() == 0, capsys.readouterr()
    capsys.readouterr()
    requests = []

    async def respond(client, request, **kwargs):
        if request.method == "GET":
            return httpx.Response(200, json=route_catalog(), request=request)
        requests.append(json.loads(request.content)["model"])
        return completion(request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    monkeypatch.setattr(sys, "argv", [*office_cli, "--model", model])
    assert cli.main() == 0, capsys.readouterr()
    assert requests == [wire]
    assert json.loads((tmp_path / "state/settings.json").read_text()) == {"enable_raccoon_auto_route": enabled}


def test_interactive_hidden_saved_model_can_open_and_switch_without_probe(
        office_cli, tmp_path, monkeypatch, capsys):
    saved = tmp_path / "state" / "settings.json"
    saved.write_text('{"model":"fixture-chat-a"}', encoding="utf-8")

    async def respond(client, request, **kwargs):
        assert request.method == "GET" and request.url.path.endswith("/model_catalog")
        return httpx.Response(200, json=route_catalog(), request=request)

    async def interactive(session, **kwargs):
        assert models.raccoon_model_blocked(session)
        assert models.set_model(session, "sn-real")["model"] == "sn-real"
        assert not models.raccoon_model_blocked(session)
        return 0

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    monkeypatch.setattr(cli, "_probe_llm_api", AsyncMock(side_effect=AssertionError("unexpected probe")))
    monkeypatch.setattr(cli, "_run_interactive_terminal", interactive)
    monkeypatch.setattr(sys, "argv", [arg for arg in office_cli[:-4] if arg != "--no-verify-api"])
    assert cli.main() == 0, capsys.readouterr()
    cli._probe_llm_api.assert_not_awaited()
    assert json.loads(saved.read_text()) == {"model": "fixture-chat-a"}


@pytest.mark.asyncio
async def test_profile_list_filters_official_ids_not_provider_or_profile_names(tmp_path, office_login):
    _save_office_profile(office_login, "raccoon-experimental")
    session, raw = make_session(tmp_path, model="custom-Raccoon", api_base="https://example.com/v1")
    try:
        assert [r["id"] for r in models.model_options(session.config, session)] == ["custom-Raccoon"]
        assert models.set_model(session, "raccoon-custom")["model"] == "raccoon-custom"
    finally:
        await raw.aclose()


@pytest.mark.parametrize("failure", ["offline", "invalid", "not-listed", "missing-default", "empty"])
def test_unverified_blank_model_cannot_reach_probe_or_chat(office_cli, monkeypatch, capsys, failure):
    calls = []

    async def respond(client, request, **kwargs):
        calls.append(request.method)
        if failure == "offline":
            raise httpx.ReadTimeout("offline", request=request)
        if failure == "invalid":
            return httpx.Response(200, content=b"{", request=request)
        payload = full_catalog()
        chat = payload["data"]["categories"][1]
        if failure == "not-listed":
            chat["default_model"] = "retired-raccoon"
        elif failure == "missing-default":
            chat.pop("default_model")
        else:
            chat["models"] = []
        return httpx.Response(200, json=payload, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    args = [arg for arg in office_cli if arg != "--no-verify-api"]
    monkeypatch.setattr(sys, "argv", [*args, "--model", ""])
    code = cli.main()
    captured = capsys.readouterr()
    assert code == 1 and calls == ["GET"], captured
    error = json.loads(captured.out)["error"]
    assert "verified non-Raccoon" in error and "--model" in error and "enable_raccoon_auto_route true" in error


@pytest.mark.asyncio
@pytest.mark.parametrize("initial", ["fixture-chat-a", "", "retired-Raccoon"])
async def test_manual_and_automatic_summary_cannot_use_a_disabled_model(
        tmp_path, office_login, monkeypatch, initial):
    from box_agent.cli_settings import CLISettings
    from box_agent.context_control import compact_session
    from box_agent.llm import SessionBoundLLM
    from tests.test_context_control import OfflineSummaryModel, fixture_history

    session, raw = make_session(tmp_path, model=initial, api_base=RACCOON_API_BASE,
                                api_key="box-agent-auth-json", auth_file=str(office_login))
    session._terminal_settings = CLISettings()
    session.agent.messages[:] = fixture_history()
    models._apply_catalog_capabilities(raw, models._catalog_chat_models(route_catalog()))
    before = list(session.agent.messages)
    summary_clients = []

    async def record(client, messages, **kwargs):
        summary_clients.append(client.model)
        async for event in OfflineSummaryModel().generate_stream(messages, **kwargs):
            yield event

    monkeypatch.setattr(SessionBoundLLM, "generate_stream", record)
    try:
        with pytest.raises(ValueError, match="enable_raccoon_auto_route"):
            await compact_session(session)
        assert not session.turn_active and session.agent.messages == before and not summary_clients
        models.set_model(session, "sn-real")
        assert session.build_run_options().summary_llm is None
        result = await compact_session(session)
        assert result["mode"] == "summary" and set(summary_clients) == {"sn-real"}
    finally:
        await raw.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("catalog_late", [True, False])
async def test_summary_binding_rechecked_after_login_metadata_or_toggle_change(tmp_path, office_login, catalog_late):
    from box_agent.cli_settings import CLISettings

    session, raw = make_session(tmp_path, model="fixture-chat-a", api_base=RACCOON_API_BASE,
                                api_key="box-agent-auth-json", auth_file=str(office_login))
    session._terminal_settings = CLISettings(enable_raccoon_auto_route=not catalog_late)
    catalog = models._catalog_chat_models(route_catalog())
    if not catalog_late:
        models._apply_catalog_capabilities(raw, catalog)
    try:
        models.set_model(session, "sn-real")
        assert session.summary_llm.model == "fixture-chat-a"
        if catalog_late:
            models._apply_catalog_capabilities(models._client(session), catalog)
        session._terminal_settings = CLISettings()
        await models.ensure_terminal_request_model(session)
        assert session.build_run_options().summary_llm is None
        assert session.agent.llm.model == "sn-real"
    finally:
        await raw.aclose()
