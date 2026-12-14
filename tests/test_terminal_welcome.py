from __future__ import annotations

import asyncio
import json
from contextlib import redirect_stdout
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from box_agent import cli, cli_theme, terminal_auth, terminal_models, terminal_welcome
from box_agent.cli_screen import ScreenTranscript, TranscriptControl


@pytest.fixture
def office(tmp_path, monkeypatch):
    auth_file = tmp_path / "auth.json"
    auth_file.write_text('{"access_token":"fixture-token","office_identity":"personal"}', encoding="utf-8")
    monkeypatch.setattr(terminal_auth, "office_auth_path", lambda: auth_file)
    monkeypatch.delenv("RACCOON_PRIVATE_DEPLOYMENT", raising=False)
    llm = SimpleNamespace(provider="openai", model="id-a", api_base=terminal_auth.RACCOON_API_BASE,
                          api_key="box-agent-auth-json", auth_token="", auth_file=str(auth_file),
                          _client=SimpleNamespace())
    renderer = SimpleNamespace(theme=cli_theme.resolve_theme("plain", color=False))
    return SimpleNamespace(config=SimpleNamespace(llm=llm), agent=SimpleNamespace(llm=llm, _cli_renderer=renderer),
                           raccoon_thinking_level="level_4")


def mock_office(monkeypatch, handler):
    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(handler)))


def catalog():
    return {"code": 0, "data": {"categories": [{"type": "chat", "models": [
        {"model_name": "id-a", "display_name": "Public A", "description": "Old label"},
        {"model_name": "id-b", "description": "Public B"},
        {"model_name": "id-c", "display_name": "Bad\nlabel", "description": ""},
    ]}]}}


@pytest.mark.asyncio
async def test_office_header_uses_catalog_and_refreshes_in_place_without_network(office, monkeypatch, tmp_path):
    calls = []

    def respond(request):
        assert request.method == "GET" and request.url.scheme == "https" and request.url.host == "xiaohuanxiong.com"
        assert request.headers["Authorization"] == "Bearer fixture-token" and "X-Org-Code" not in request.headers
        calls.append(request.url.path)
        if request.url.path.endswith("user_info"):
            return httpx.Response(200, json={"code": 0, "data": {
                "pro_office_enabled": True, "office_identity": "personal", "name": "private-name",
                "orgs": [{"code": "other", "name": "private-organization"}],
            }})
        return httpx.Response(200, json=catalog())

    mock_office(monkeypatch, respond)
    stream = ScreenTranscript()
    control = TranscriptControl(stream)

    def visible(width=80):
        page = control.create_content(width, 10)
        return "\n".join("".join(text for _, text in page.get_line(i)) for i in range(page.line_count))

    with redirect_stdout(stream):
        refresh = await cli._print_terminal_header(office, None, tmp_path, "session")
        print("unchanged history")
    assert "Public A xhigh · Personal Pro\n" in visible()
    assert "private-" not in visible() and "fixture-token" not in visible()
    assert office.agent.llm.model == "id-a" and office.raccoon_thinking_level == "level_4"
    office.agent.llm.model = "id-b"
    office.raccoon_thinking_level = "level_5"
    await refresh()
    assert "Public B max · Personal Pro" in visible()
    assert "Public A" not in visible() and visible().count("unchanged history") == 1
    assert "Public B max · Personal Pro" in visible(42)
    office.agent.llm.model = "id-c"
    await refresh()
    assert "id-c max · Personal Pro" in visible()
    terminal_models._apply_catalog_capabilities(office.agent.llm, [
        {"model_name": "id-c", "description": "Fresh", "raccoon_thinking": None}
    ])
    await refresh()
    assert "Fresh max · Personal Pro" in visible()
    stream.clear()
    stream.write("after clear\n")
    await refresh()
    assert visible().strip() == "after clear"
    stream.clear()
    await refresh(reset=True)
    assert "Fresh max · Personal Pro" in visible() and "after clear" not in visible()
    office.agent.llm.model = "id-d"
    await refresh()
    assert "id-d max · Personal Pro" in visible() and "Fresh" not in visible()
    assert sorted(calls) == ["/api/web/auth/v1/user_info", "/api/web/llm/v2/model_catalog"]


@pytest.mark.asyncio
async def test_enterprise_uses_current_org_and_drops_old_labels_after_account_switch(office, monkeypatch):
    auth = Path(office.agent.llm.auth_file)
    auth.write_text(json.dumps({"access_token": "fixture-token", "office_identity": "org-b"}))
    terminal_models._apply_catalog_capabilities(office.agent.llm, terminal_models._catalog_chat_models(catalog()))

    def respond(request):
        assert request.url.path.endswith("user_info") and request.headers["X-Org-Code"] == "org-b"
        return httpx.Response(200, json={"code": 0, "data": {
            "office_identity": "org-b", "orgs": [{"code": "org-a"}, {"code": "org-b", "name": "Private"}],
            "pro_office_enabled": True, "is_office_university_applied": True,
        }})

    mock_office(monkeypatch, respond)
    info = await terminal_welcome.welcome_info(office)
    assert info.labels(office) == ("Public A", "xhigh", "Enterprise Standard")
    assert "Private" not in repr(info) and "fixture-token" not in repr(info)
    auth.write_text('{"access_token":"other-token","office_identity":"personal"}')
    assert info.labels(office) == ("id-a", "xhigh", "openai")


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["redirect", "timeout", "invalid"])
async def test_account_failure_keeps_model_and_does_not_forward_credentials(office, monkeypatch, failure):
    async def respond(request):
        assert request.url.host == "xiaohuanxiong.com"
        if request.url.path.endswith("model_catalog"):
            return httpx.Response(200, json=catalog())
        if failure == "redirect":
            return httpx.Response(302, headers={"Location": "https://example.com/private"})
        if failure == "timeout":
            await asyncio.Event().wait()
        return httpx.Response(200, json={"code": 0, "data": {"pro_office_enabled": "private"}})

    mock_office(monkeypatch, respond)
    monkeypatch.setattr(terminal_welcome, "_LOOKUP_TIMEOUT", 0.2)
    info = await asyncio.wait_for(terminal_welcome.welcome_info(office), timeout=3)
    assert info.labels(office) == ("Public A", "xhigh", "openai")


@pytest.mark.asyncio
@pytest.mark.parametrize("override", [
    {"api_base": "https://example.com/api/web/llm/v2"}, {"api_key": "fixture-key"},
    {"auth_token": "explicit-token"}, {"auth_file": ""},
])
async def test_non_office_never_fetches_account(office, monkeypatch, override):
    vars(office.agent.llm).update(override)
    mock_office(monkeypatch, lambda _: pytest.fail("unexpected account request"))
    info = await terminal_welcome.welcome_info(office)
    assert info.labels(office) == ("id-a", "level_4", "openai")


def test_personal_and_education_names_exclude_private_data():
    assert terminal_welcome._plan_name({"pro_office_enabled": False}, "personal") == "Personal Free"
    assert terminal_welcome._plan_name(
        {"is_office_university_applied": True, "office_applied_university_name": "Private"}, ""
    ) == "Education"
    assert terminal_welcome._plan_name({"office_identity": "org-a"}, "org-b") is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("default", "label"), [
    ("id-b", "Public B"), ("retired", "Gateway default"), (None, "Gateway default"),
])
async def test_empty_model_only_uses_explicit_chat_catalog_default(office, monkeypatch, default, label):
    office.agent.llm.model = ""
    payload = catalog()
    if default:
        payload["data"]["categories"][0]["default_model"] = default

    def respond(request):
        if request.url.path.endswith("user_info"):
            return httpx.Response(200, json={"code": 0, "data": {"pro_office_enabled": True}})
        return httpx.Response(200, json=payload)

    mock_office(monkeypatch, respond)
    info = await terminal_welcome.welcome_info(office)
    assert info.labels(office) == (label, "xhigh", "Personal Pro")
    assert office.agent.llm.model == ""
    assert terminal_welcome.WelcomeInfo().labels(office)[0] == "Gateway default"


@pytest.mark.asyncio
async def test_welcome_reloads_once_per_active_login_and_not_during_redraw(office, monkeypatch, tmp_path):
    calls = []
    stream = ScreenTranscript()
    auth = Path(office.agent.llm.auth_file)
    terminal_models._apply_catalog_capabilities(office.agent.llm, terminal_models._catalog_chat_models(catalog()))

    def header():
        return stream._entries[0].display_text(100)

    def respond(request):
        if request.url.path.endswith("model_catalog"):
            payload = catalog()
            payload["data"]["categories"][0]["models"][0]["display_name"] = "New name"
            return httpx.Response(200, json=payload)
        token = request.headers["Authorization"]
        calls.append(token)
        if len(calls) > 1:
            assert "Personal" not in header()
        return httpx.Response(200, json={"code": 0, "data": {"pro_office_enabled": token != "Bearer new-account"}})

    mock_office(monkeypatch, respond)
    with redirect_stdout(stream):
        refresh = await cli._print_terminal_header(office, None, tmp_path, "session")
    assert "Public A xhigh · Personal Pro" in header()
    for token, plan in (("rotated", "Personal Pro"), ("new-account", "Personal Free")):
        auth.write_text(json.dumps({"access_token": token, "office_identity": "personal"}))
        await refresh()
        assert f"New name xhigh · {plan}" in header()
        await refresh()
    office.agent.llm.api_base = "https://example.com/v1"
    await refresh()
    assert "id-a level_4 · openai" in header()
    office.agent.llm.api_base = terminal_auth.RACCOON_API_BASE
    await refresh()
    assert "New name xhigh · Personal Free" in header()
    await refresh()
    assert calls == ["Bearer fixture-token", "Bearer rotated", "Bearer new-account", "Bearer new-account"]
