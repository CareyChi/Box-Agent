"""小浣熊模型目录、自动压缩档位持久化和下一轮真实输入预算。"""

import asyncio
from contextlib import closing
from types import SimpleNamespace
import json
import sys

import httpx
import pytest

from box_agent import cli, terminal_context_window, terminal_models as models
from box_agent.config import LLMConfig, derive_context_token_limit
from box_agent.context_control import (
    autocompact_options, configure_context, context_breakdown, context_status, set_autocompact_window,
)
from box_agent.plugins.builtins import SessionCleanup
from box_agent.session_control import SessionConfigurationBusyError, SessionService
from box_agent.terminal_auth import RACCOON_API_BASE, terminal_model_profile_path
from tests.test_cli_office_effort import completion, full_catalog, office_cli, office_login
from tests.test_cli_startup_attach import start_terminal
from tests.test_terminal_models import make_session, raccoon_profile


def _office(tmp_path, auth, catalog, *, model="fixture-chat-a"):
    session, raw = make_session(tmp_path / "state", model=model, api_base=RACCOON_API_BASE,
                                auth_file=str(auth), api_key="box-agent-auth-json")
    models._apply_catalog_capabilities(raw, models._catalog_chat_models(catalog))
    return session, raw


@pytest.mark.asyncio
async def test_catalog_cap_and_persistent_selection_follow_only_the_chosen_model(tmp_path, office_login, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    settings = tmp_path / "state" / "settings.json"
    settings.parent.mkdir(exist_ok=True)
    settings.write_text('{"effort":"high"}', encoding="utf-8")
    catalog = full_catalog()
    first, second, _ = catalog["data"]["categories"][1]["models"]
    first["params"]["max_tokens"] = 262144
    second["params"]["context_window"] = 262144
    session, raw = _office(tmp_path, office_login, catalog)
    try:
        await models.ensure_context_window(session)
        assert autocompact_options(session) == {
            "source": "catalog", "window": 400_000, "maximum": 1_000_000, "default": 400_000,
            "choices": list(range(100_000, 1_000_001, 100_000)), "custom": False,
        }
        assert context_status(session)["input_limit"] == derive_context_token_limit(400_000, 8000)
        await set_autocompact_window(session, 1_000_000)
        models.set_effort(session, "high")
        assert context_status(session)["context_window"] == 1_000_000
        assert session.session_llm.context_window == session.config.llm.context_window == 1_000_000
        assert session.agent.token_limit == derive_context_token_limit(1_000_000, 8000)
        assert raw.context_window == 180_000
        receipt = models.set_model(session, "fixture-chat-b")
        assert receipt["context_window"] == 262144 and receipt["capability_source"] == "catalog"
        assert autocompact_options(session)["choices"] == [100_000, 200_000, 262144]
        assert not autocompact_options(session)["custom"]
        await set_autocompact_window(session, 100_000)
        models.set_model(session, "fixture-chat-a")
        assert autocompact_options(session)["window"] == 1_000_000
        saved = json.loads(settings.read_text(encoding="utf-8"))
        assert saved["effort"] == "high"
        assert sorted(saved["autocompactWindows"].values()) == [100_000, 1_000_000]
        assert not any(value in str(saved) for value in ("fixture-office", "fixture-chat-a", str(office_login)))
    finally:
        await raw.aclose()

    fresh, raw = _office(tmp_path, office_login, catalog)
    try:
        await models.ensure_context_window(fresh)
        assert autocompact_options(fresh)["window"] == 1_000_000
        restored = await set_autocompact_window(fresh, None)
        assert restored["window"] == 400_000 and not restored["custom"]
        models.set_model(fresh, "fixture-chat-b")
        assert autocompact_options(fresh)["window"] == 100_000
        assert list(json.loads(settings.read_text(encoding="utf-8"))["autocompactWindows"].values()) == [100_000]
    finally:
        await raw.aclose()


@pytest.mark.asyncio
async def test_same_model_id_keeps_distinct_profile_routes(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    profiles = {name: {
        "profileId": name, "profileRevision": name, "provider": "openai",
        "apiBase": f"https://{name}.example/v1", "apiKey": "fixture-key", "authFile": "",
        "defaultModel": "same-id", "contextWindow": maximum, "maxTokens": 8000,
    } for name, maximum in [("one", 1_048_576), ("two", 256_000)]}
    path = terminal_model_profile_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "profiles": profiles}), encoding="utf-8")
    session, raw = make_session(tmp_path)
    cleanup = SessionCleanup()
    session.plugin_session = SimpleNamespace(resources=SimpleNamespace(cleanup=cleanup))
    try:
        await models.ensure_context_window(session)
        models.set_model(session, "same-id", profile_revision="one")
        options = autocompact_options(session)
        assert options["source"] == "profile" and options["window"] == 400_000
        assert options["choices"][-2:] == [1_000_000, 1_048_576]
        await set_autocompact_window(session, 200_000)
        models.set_model(session, "same-id", profile_revision="two")
        assert autocompact_options(session)["window"] == 256_000
        await set_autocompact_window(session, 100_000)
        models.set_model(session, "same-id", profile_revision="one")
        assert autocompact_options(session)["window"] == 200_000
    finally:
        await cleanup.aclose()
        await raw.aclose()


@pytest.mark.asyncio
async def test_tiny_window_output_reserve_and_changed_ceiling(tmp_path, office_login, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    catalog = full_catalog()
    first, second, _ = catalog["data"]["categories"][1]["models"]
    second["params"].update(context_window=4096, max_tokens=1024)
    session, raw = _office(tmp_path, office_login, catalog)
    try:
        await models.ensure_context_window(session)
        await set_autocompact_window(session, 700_000)
        models.set_model(session, "fixture-chat-b")
        assert autocompact_options(session)["choices"] == [4096]
        assert session.agent.token_limit == derive_context_token_limit(4096, 1024)
        assert session.session_llm._delegate._client.max_output_tokens == 1024
        assert raw.max_output_tokens == 8000
        models.set_model(session, "fixture-chat-a")
        assert session.session_llm._delegate._client.max_output_tokens == 8000
        assert session.agent.token_limit == derive_context_token_limit(700_000, 8000)
        first["params"]["context_window"] = 262144
        models._apply_catalog_capabilities(session.session_llm._delegate, models._catalog_chat_models(catalog))
        await models.ensure_context_window(session)
        assert autocompact_options(session)["window"] == 262144
        assert session.agent.token_limit == derive_context_token_limit(262144, 8000)
        second["params"]["max_tokens"] = 0
        models._apply_catalog_capabilities(session.session_llm._delegate, models._catalog_chat_models(catalog))
        models.set_model(session, "fixture-chat-b")
        assert session.agent.token_limit == derive_context_token_limit(4096, 2048)
    finally:
        await raw.aclose()


@pytest.mark.asyncio
async def test_declared_window_is_fallback_and_writes_are_atomic(tmp_path, office_login, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    catalog = full_catalog()
    catalog["data"]["categories"][1]["models"][0]["params"].update(context_window=True, max_tokens=-1)
    session, raw = _office(tmp_path, office_login, catalog)
    try:
        await models.ensure_context_window(session)
        before = autocompact_options(session)
        assert before["source"] == "config" and before["window"] == 180_000
        for value in (0, 100000.0, True, 150_000, 200_000):
            with pytest.raises(ValueError):
                await set_autocompact_window(session, value)
        session._preparing_input = True
        with pytest.raises(SessionConfigurationBusyError):
            await set_autocompact_window(session, 100_000)
        session._preparing_input = False

        def fail(*args, **kwargs):
            raise OSError("read only")

        monkeypatch.setattr(terminal_context_window, "update_settings", fail)
        with pytest.raises(OSError):
            await set_autocompact_window(session, 100_000)
        assert autocompact_options(session) == before
        assert not (tmp_path / "state" / "settings.json").exists()
    finally:
        await raw.aclose()


@pytest.mark.asyncio
async def test_breakdown_is_raw_total_and_preserves_independent_input_policy(tmp_path, office_login, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    session, raw = _office(tmp_path, office_login, full_catalog())
    try:
        await models.ensure_context_window(session)
        configure_context(session, token_budget=120_000, compact_threshold=0.75)
        await set_autocompact_window(session, 300_000)
        view = context_status(session)
        assert view["maximum_window"] == 1_000_000
        assert view["context_window"] == 300_000 and view["input_limit"] == 120_000
        assert view["trigger_tokens"] == 90_000
        assert view["utilization"] == view["estimated_tokens"] / 300_000
        details = []

        def capture(current, projected, definitions, count_text, result):
            details.append((current, result))

        split = context_breakdown(session, details=capture)
        assert details == [(session, split)]
        assert sum(split[name] for name in ("system_prompt", "tool_definitions", "messages")) == view["estimated_tokens"]
        assert split["auto_compact_reserve"] == 210_000
        assert split["free"] + view["estimated_tokens"] == 90_000
        configure_context(session, auto_compact=False)
        assert context_breakdown(session)["auto_compact_reserve"] == 0
        assert session.agent.token_limit == derive_context_token_limit(300_000, 8000)
    finally:
        await raw.aclose()


@pytest.mark.parametrize("conservative", [False, True])
def test_saved_selection_reaches_first_request_in_new_cli_session(
        office_cli, office_login, tmp_path, monkeypatch, capsys, conservative):
    if conservative:
        from box_agent.cli_settings import save_settings
        save_settings({"conservative_compaction_reserve": True}, workspace=tmp_path)

    async def save_choice():
        session, raw = _office(tmp_path, office_login, full_catalog())
        try:
            await models.ensure_context_window(session)
            await set_autocompact_window(session, 300_000)
        finally:
            await raw.aclose()

    asyncio.run(save_choice())
    calls = []

    async def respond(client, request, **kwargs):
        calls.append((request.method, request.url.path))
        if request.method == "GET":
            return httpx.Response(200, json=full_catalog(), request=request)
        return completion(request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    monkeypatch.setattr(sys, "argv", [*office_cli, "--session-id", "new-context"])
    code = cli.main()
    captured = capsys.readouterr()
    assert code == 0, captured
    assert json.loads(captured.out)["final_content"].strip() == "Verified."
    assert calls == [("GET", "/api/web/llm/v2/model_catalog"), ("POST", "/api/web/llm/v2/chat/completions")]
    with closing(SessionService().open("new-context")) as log:
        request, = [entry["data"] for entry in log.events if entry["type"] == "request/context"]
    if conservative:
        assert request["tokenLimit"] == derive_context_token_limit(300_000, 2048)
        assert "relativeBudget" not in request
    else:
        assert request["tokenLimit"] == 298_975
        assert request["relativeBudget"] == {"softInputLimit": 270_000, "hardInputLimit": 298_975}


@pytest.mark.asyncio
async def test_unknown_model_never_inherits_same_provider_base_model_capacity(tmp_path):
    session, raw = make_session(tmp_path, model="fixture-a")
    raw.context_window = 1_000_000
    session._terminal_base_client = raw
    try:
        await models.ensure_context_window(session)
        assert autocompact_options(session)["maximum"] == 1_000_000
        models.set_model(session, "fixture-b")
        unknown = autocompact_options(session)
        assert unknown["source"] == "fallback"
        assert unknown["window"] == unknown["maximum"] == LLMConfig().context_window
        assert session.agent.token_limit == derive_context_token_limit(unknown["window"], raw.max_output_tokens)
        models.set_model(session, "fixture-a")
        assert autocompact_options(session)["maximum"] == 1_000_000
    finally:
        await raw.aclose()


@pytest.mark.parametrize("changed,offline", [
    ({"access_token": "second"}, False), ({"office_identity": "second"}, False),
    ({"office_identity": "second"}, True),
])
def test_normal_prompt_rebinds_window_after_login_change(
        office_cli, office_login, monkeypatch, capsys, changed, offline):
    calls = []
    original = cli._run_session_turn

    async def respond(client, request, **kwargs):
        calls.append(request.method)
        if request.method == "GET":
            payload = full_catalog()
            if len(calls) > 1:
                if offline:
                    raise httpx.ReadTimeout("offline", request=request)
                payload["data"]["categories"][1]["models"][0]["params"]["context_window"] = 200_000
            return httpx.Response(200, json=payload, request=request)
        return completion(request)

    async def after_switch(session, **kwargs):
        assert context_status(session)["context_window"] == 400_000
        office_login.write_text(json.dumps({"access_token": "fixture-office", **changed}), encoding="utf-8")
        # 欢迎区读取模型名时可能已清除旧目录；不打开上下文面板，直接发起正常轮次。
        assert models.cached_model_catalog(models._client(session)) is None
        assert calls == ["GET"]
        result = await original(session, **kwargs)
        assert context_status(session)["context_window"] == (32768 if offline else 200_000)
        await models.ensure_turn_context_window(session)
        return result

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    monkeypatch.setattr(cli, "_run_session_turn", after_switch)
    monkeypatch.setattr(sys, "argv", [*office_cli, "--session-id", "switch-context"])
    code = cli.main()
    captured = capsys.readouterr()
    assert code == 0, captured
    assert calls == ["GET", "GET", "POST"]
    with closing(SessionService().open("switch-context")) as log:
        limits = [entry["data"]["tokenLimit"] for entry in log.events if entry["type"] == "request/context"]
    assert limits == [(32768 if offline else 200_000) - 1025]


def test_headless_stale_profile_uses_live_window_and_middle_effort_without_saved_effort_warning(
        office_cli, office_login, tmp_path, monkeypatch, capsys):
    home = tmp_path / "state"
    profile = raccoon_profile("stale", office_login)
    profile.update(defaultModel="fixture-chat-a",
                   raccoonThinkingModels={"fixture-chat-a": profile["raccoonThinkingModels"]["catalog-model"]})
    registry = terminal_model_profile_path()
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(json.dumps({"version": 1, "profiles": {"stale": profile}}), encoding="utf-8")
    saved = home / "settings.json"
    saved.write_text('{"effort":"xhigh"}', encoding="utf-8")
    calls = []
    bodies = []

    async def respond(client, request, **kwargs):
        calls.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json=full_catalog(), request=request)
        bodies.append(json.loads(request.content))
        return completion(request)

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    monkeypatch.setattr(sys, "argv", [*office_cli, "--session-id", "default-context"])
    code = cli.main()
    captured = capsys.readouterr()
    assert code == 0, captured
    assert calls == ["GET", "POST"]
    # 无头调用不恢复用户档位；档案只有 level_1，在线目录的五档中位为 level_3。
    body, = bodies
    assert body["model"] == "fixture-chat-a"
    assert body["raccoon_thinking_level"] == "level_3" and "reasoning_effort" not in body
    assert "using provider default" not in captured.err and "Unsupported effort" not in captured.err
    assert json.loads(saved.read_text(encoding="utf-8")) == {"effort": "xhigh"}
    with closing(SessionService().open("default-context")) as log:
        limits = [entry["data"]["tokenLimit"] for entry in log.events if entry["type"] == "request/context"]
    assert limits == [398_975]
