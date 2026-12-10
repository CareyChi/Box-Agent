"""Model and effort selection through the unchanged native provider clients."""

from __future__ import annotations

import json
from collections.abc import Callable
from copy import copy
from pathlib import Path
from typing import Any

from .agent_session import AgentSession
from .config import Config, HOSTED_GATEWAY_API_KEY_PLACEHOLDER, derive_context_token_limit
from .llm import LLMClient, SessionBoundLLM
from .llm.model_profiles import (
    ModelProfileUnavailable,
    _profile_image_input,
    _validate_model_profile,
    default_model_profile_registry_path,
)
from .llm.reasoning import REASONING_EFFORTS, is_raccoon_gateway, normalize_raccoon_thinking
from .schema import LLMProvider
from .terminal_auth import RACCOON_API_BASE, office_auth_path, terminal_model_profile_path


def _profiles() -> list[dict[str, Any]]:
    result = []
    office_registry = office_auth_path().with_name("model-profiles.json")
    seen = set()
    sources = [("native", default_model_profile_registry_path()),
               ("office", office_registry), ("terminal", terminal_model_profile_path())]
    for source, path in sources:
        resolved_path = path.resolve()
        if resolved_path in seen:
            continue
        seen.add(resolved_path)
        if not path.exists():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("version") != 1:
            raise ModelProfileUnavailable("model profile registry version is unsupported")
        profiles = payload.get("profiles")
        if not isinstance(profiles, dict):
            raise ModelProfileUnavailable("model profile registry is invalid")
        for order, (revision, raw) in enumerate(profiles.items()):
            if source == "office" and (not isinstance(raw, dict) or raw.get("provider") != "openai" or str(raw.get("apiBase") or "").rstrip("/") != RACCOON_API_BASE):
                continue
            profile = _validate_model_profile(revision, raw)
            if source == "office":
                profile.update(apiKey=HOSTED_GATEWAY_API_KEY_PLACEHOLDER, authFile=str(office_auth_path()))
            imported = raw.get("importSource") if isinstance(raw.get("importSource"), dict) else {}
            shared_import = (
                source == "terminal" and imported.get("kind") == "office"
                and Path(str(imported.get("path") or "")).resolve() == office_registry.resolve()
                and profile["authFile"] and Path(profile["authFile"]).expanduser().resolve() == office_auth_path().resolve()
            )
            profile["_catalog_priority"] = -1 if shared_import else {"native": 0, "office": 1, "terminal": 2}[source]
            profile["_catalog_created_at"] = raw.get("createdAt") if isinstance(raw.get("createdAt"), str) else ""
            profile["_catalog_order"] = order
            result.append(profile)
    return result


def _profile_order(profile: dict[str, Any]) -> tuple[int, str, int]:
    return profile["_catalog_priority"], profile["_catalog_created_at"], profile["_catalog_order"]


def _profile_route(profile: dict[str, Any]) -> tuple[str, ...]:
    return (profile["profileId"], profile["defaultModel"], profile["provider"],
            profile["apiBase"], profile["authFile"], profile["apiKey"])


def _client(session: AgentSession) -> LLMClient:
    llm = session.agent.llm
    return llm._delegate if isinstance(llm, SessionBoundLLM) else llm


def _require_idle(session: AgentSession) -> None:
    if session.turn_active or session.run_handle.is_active:
        raise ValueError("Finish or interrupt the current turn before changing the model or effort")


def model_options(config: Config, session: AgentSession | None = None) -> list[dict[str, Any]]:
    current = session.agent.llm.model if session is not None else config.llm.model
    provider = config.llm.provider
    rows = [{
        "id": current, "label": current or "Gateway default", "provider": provider,
        "selected": True, "profile_revision": None,
    }]
    latest: dict[tuple[str, ...], dict[str, Any]] = {}
    for profile in _profiles():
        route = _profile_route(profile)
        if route not in latest or _profile_order(profile) > _profile_order(latest[route]):
            latest[route] = profile
    for profile in latest.values():
        models = dict.fromkeys([profile["defaultModel"], *profile["raccoonThinkingModels"]])
        for model in models:
            rows.append({
                "id": model,
                "label": f"{model} ({profile['profileId']})",
                "provider": profile["provider"],
                "profile_revision": profile["profileRevision"],
                "profile_id": profile["profileId"],
                "selected": model == current and profile["apiBase"] == config.llm.api_base.rstrip("/"),
            })
    return rows


def _matching_profile(client: LLMClient, model: str, *, credentials: bool = True) -> dict[str, Any] | None:
    provider = client.provider.value if isinstance(client.provider, LLMProvider) else client.provider
    matches = [p for p in _profiles()
               if p["apiBase"] == client.api_base.rstrip("/") and p["provider"] == provider
               and (not credentials or (p["authFile"] == client.auth_file and p["apiKey"] == client.api_key))
               and (p["defaultModel"] == model or model in p["raccoonThinkingModels"])]
    return max(matches, key=_profile_order) if matches else None


def _thinking_capability(client: LLMClient) -> dict[str, Any] | None:
    capability = normalize_raccoon_thinking(
        getattr(client._client, "raccoon_thinking_models", {}).get(client.model)
    )
    if capability is not None:
        return capability
    profile = _matching_profile(client, client.model)
    if profile is None and not client.auth_file:
        profile = _matching_profile(client, client.model, credentials=False)
    return profile["raccoonThinkingModels"].get(client.model) if profile else None


def _native_effect(client: LLMClient, effort: str, tools: list[Any]) -> dict[str, Any]:
    bound = client.for_reasoning_effort(effort)._client
    if client.provider == LLMProvider.ANTHROPIC:
        params = bound._request_body_params(None, [], tools, thinking_enabled=effort != "fast")
    else:
        params = bound._request_body_params(
            [], tools, max_tokens=client.max_output_tokens,
            thinking_enabled=effort != "fast", stream=False,
        )
    return {key: params[key] for key in ("thinking", "reasoning_effort", "extra_body", "enable_thinking")
            if key in params}


def _effort_options(
    client: LLMClient, tools: list[Any], *, reasoning_effort: str | None = None,
    raccoon_thinking_level: str | None = None,
) -> list[dict[str, Any]]:
    capability = _thinking_capability(client)
    if is_raccoon_gateway(client._client) and (capability is None or capability.get("managed") is not False):
        if capability is None:
            return []
        levels = ([{"value": "off", "label": "Off"}] if capability["can_disable"] else [])
        levels += capability["display_levels"]
        return [{
            "id": item["value"], "label": item["label"],
            "effective": {"raccoon_thinking_level": item["value"]},
            "source": "raccoon_catalog",
            "selected": raccoon_thinking_level == item["value"],
        } for item in levels]
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for effort in REASONING_EFFORTS:
        try:
            effect = _native_effect(client, effort, tools)
        except ValueError:
            continue
        signature = json.dumps(effect, sort_keys=True)
        if signature in seen:
            continue
        seen.add(signature)
        rows.append({
            "id": effort, "label": effort, "effective": effect,
            "source": "native_provider_parameters", "selected": reasoning_effort == effort,
        })
    return rows if len(rows) > 1 else []


def effort_options(session: AgentSession) -> list[dict[str, Any]]:
    return _effort_options(_client(session), list(session.agent.tools.values())[:1],
                           reasoning_effort=session.reasoning_effort,
                           raccoon_thinking_level=session.raccoon_thinking_level)


def _clean_effort(client: LLMClient) -> LLMClient:
    result = copy(client)
    result._client = copy(client._client)
    for owner in (result, result._client):
        for attribute in ("reasoning_effort", "raccoon_thinking_level"):
            owner.__dict__.pop(attribute, None)
    return result


def _bind(session: AgentSession, client: LLMClient) -> None:
    bound = session.session_llm
    if bound is None:
        bound = session.agent.llm if isinstance(session.agent.llm, SessionBoundLLM) else SessionBoundLLM(client)
        session.session_llm = bound
    bound._reasoning_effort = session.reasoning_effort
    bound._raccoon_thinking_level = session.raccoon_thinking_level
    bound.bind(client)
    bound.context_window = client.context_window
    bound.max_output_tokens = client.max_output_tokens
    session.agent.llm = bound


def _profile_client(profile: dict[str, Any], model: str, previous: LLMClient) -> LLMClient:
    client = LLMClient(
        api_key=profile["apiKey"], provider=LLMProvider(profile["provider"]),
        api_base=profile["apiBase"], model=model,
        retry_config=previous.retry_config, max_output_tokens=profile["maxTokens"],
        context_window=profile["contextWindow"] if model == profile["defaultModel"] else None,
        max_request_body_bytes=profile["maxRequestBodyBytes"], auth_file=profile["authFile"],
        timeout=profile["timeout"], image_input=_profile_image_input(profile, model, previous),
        reasoning_effort_when_disabled=profile.get("reasoningEffortWhenDisabled"),
    )
    if client.provider == LLMProvider.OPENAI and profile["authFile"]:
        client._client.raccoon_thinking_models = profile["raccoonThinkingModels"]
    return client


def set_model(
    session: AgentSession, model: str, *, profile_revision: str | None = None,
    before_bind: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Change the next request, keeping transport identity and session history."""
    _require_idle(session)
    model = model.strip()
    old = _client(session)
    if not model and not is_raccoon_gateway(old._client):
        raise ValueError("Model must not be empty")
    profiles = _profiles()
    profile = next((p for p in profiles if p["profileRevision"] == profile_revision), None) if profile_revision else _matching_profile(old, model)
    if profile_revision and profile is None:
        raise ModelProfileUnavailable("Requested model profile revision is unavailable")
    if profile is None:
        client = _clean_effort(old.for_model(model) if model else old)
        if not model:
            client.model = client._client.model = ""
            client.context_window = None
    elif (profile["apiBase"] == old.api_base.rstrip("/") and profile["provider"] == old.provider.value
          and profile["authFile"] == old.auth_file and profile["apiKey"] == old.api_key
          and profile["timeout"] == old.timeout):
        client = _clean_effort(old.for_model(model, max_output_tokens=profile["maxTokens"]))
        client.context_window = profile["contextWindow"] if model == profile["defaultModel"] else None
        image_input = _profile_image_input(profile, model, old)
        client.capabilities = {"image_input": image_input} if image_input is not None else {}
        for owner in (client, client._client):
            owner.max_request_body_bytes = profile["maxRequestBodyBytes"]
            owner.reasoning_effort_when_disabled = profile.get("reasoningEffortWhenDisabled")
        if profile["authFile"]:
            client._client.raccoon_thinking_models = profile["raccoonThinkingModels"]
    else:
        if session.plugin_session is None:
            raise ValueError("Changing provider profiles requires a managed session")
        client = _profile_client(profile, model, old)
        session.plugin_session.resources.cleanup.push_async_callback(client.aclose)
    window = client.context_window
    native_limit = derive_context_token_limit(window, client.max_output_tokens) if window is not None else None
    previous_effort = session.raccoon_thinking_level or session.reasoning_effort
    supported_efforts = [choice["id"] for choice in _effort_options(client, list(session.agent.tools.values())[:1])]
    preserved = bool(previous_effort and previous_effort in supported_efforts)
    effective_limit = native_limit if native_limit is not None else session.agent.token_limit
    if native_limit is not None and hasattr(session, "_context_native_limit"):
        budget = getattr(session, "context_policy", {}).get("token_budget")
        effective_limit = min(effective_limit, budget) if budget else effective_limit
    receipt = {
        "model": model, "provider": client.provider.value,
        "profile_revision": profile["profileRevision"] if profile else None,
        "context_window": window, "context_token_limit": effective_limit,
        "effort": previous_effort if preserved else "default",
        "effort_reset": bool(previous_effort and not preserved),
        "supported_efforts": ["default", *supported_efforts],
        "effective": "next_request",
        "capability_source": "profile" if window is not None and profile else "existing" if window is not None else "unknown",
    }
    if before_bind is not None:
        before_bind(dict(receipt))
    if session.summary_llm is None or session.summary_llm is session.agent.llm:
        summary = SessionBoundLLM(old)
        if isinstance(session.agent.llm, SessionBoundLLM):
            summary.__dict__.update(session.agent.llm.__dict__)
        session.summary_llm = summary
    session.reasoning_effort = None
    session.raccoon_thinking_level = None
    _bind(session, client)
    if native_limit is not None:
        session.agent.token_limit = native_limit
        if hasattr(session, "_context_native_limit"):
            from .context_control import refresh_context_limit
            refresh_context_limit(session, native_limit)
    config = session.config
    if config is not None:
        config.llm.model = model
        config.llm.provider = client.provider.value
        config.llm.api_base = client.api_base
        config.llm.api_key = client.api_key
        config.llm.auth_file = client.auth_file
        config.llm.max_output_tokens = client.max_output_tokens
        if window is not None:
            config.llm.context_window = window
    if preserved:
        set_effort(session, previous_effort)
    elif previous_effort:
        session.thinking_enabled = session.agent.thinking_enabled = getattr(session, "_terminal_default_thinking", False)
    return receipt


def set_effort(session: AgentSession, effort: str) -> dict[str, Any]:
    _require_idle(session)
    if not hasattr(session, "_terminal_default_thinking"):
        session._terminal_default_thinking = session.thinking_enabled
    client = _clean_effort(_client(session))
    if effort == "default":
        session.reasoning_effort = None
        session.raccoon_thinking_level = None
        session.thinking_enabled = session.agent.thinking_enabled = session._terminal_default_thinking
        _bind(session, client)
        return {"effort": "default", "effective": "provider_default"}
    choices = {choice["id"]: choice for choice in effort_options(session)}
    if effort not in choices:
        values = ", ".join(choices) or "no declared effort controls"
        raise ValueError(f"Effort '{effort}' is unavailable for {client.model}: {values}")
    choice = choices[effort]
    if choice["source"] == "raccoon_catalog":
        capability = _thinking_capability(client)
        client._client.raccoon_thinking_models = {
            **getattr(client._client, "raccoon_thinking_models", {}), client.model: capability,
        }
        session.raccoon_thinking_level = effort
        session.reasoning_effort = None
        enabled = effort != "off"
    else:
        session.reasoning_effort = effort
        session.raccoon_thinking_level = None
        enabled = effort != "fast"
    session.thinking_enabled = enabled
    session.agent.thinking_enabled = enabled
    _bind(session, client)
    return {"effort": effort, "effective": choice["effective"], "source": choice["source"]}
