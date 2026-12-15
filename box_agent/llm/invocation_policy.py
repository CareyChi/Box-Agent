"""Call-local model and reasoning choices within the host's existing model pool."""

from __future__ import annotations

from dataclasses import dataclass
from contextlib import contextmanager
from contextvars import ContextVar
import json
from typing import Any, Sequence

from .llm_wrapper import LLMClient, SessionBoundLLM
from .reasoning import REASONING_EFFORTS, is_raccoon_gateway, normalize_raccoon_thinking
from ..schema import LLMProvider


def native_effort_effect(client: LLMClient, effort: str, tools: Sequence[Any]) -> dict[str, Any]:
    bound = client.for_reasoning_effort(effort)._client
    if client.provider == LLMProvider.ANTHROPIC:
        params = bound._request_body_params(None, [], list(tools), thinking_enabled=effort != "fast")
    else:
        params = bound._request_body_params(
            [], list(tools), max_tokens=client.max_output_tokens,
            thinking_enabled=effort != "fast", stream=False,
        )
    return {key: params[key] for key in ("thinking", "reasoning_effort", "extra_body", "enable_thinking")
            if key in params}


def effort_choices(
    client: LLMClient, tools: Sequence[Any] = (), *, capability: dict[str, Any] | None = None,
    reasoning_effort: str | None = None, raccoon_thinking_level: str | None = None,
) -> list[dict[str, Any]]:
    if is_raccoon_gateway(client._client) and (capability is None or capability.get("managed") is not False):
        if capability is None:
            return []
        levels = ([{"value": "off", "label": "Off"}] if capability["can_disable"] else [])
        levels += capability["display_levels"]
        return [{"id": item["value"], "label": item["label"],
                 "effective": {"raccoon_thinking_level": item["value"]}, "source": "raccoon_catalog",
                 "selected": raccoon_thinking_level == item["value"]} for item in levels]
    # 只提供生成接口的自定义传输无法预览原生请求，不推断可调档位。
    if not callable(getattr(client._client, "_request_body_params", None)):
        return []
    rows, seen = [], set()
    for effort in REASONING_EFFORTS:
        try:
            effect = native_effort_effect(client, effort, tools)
        except ValueError:
            continue
        signature = json.dumps(effect, sort_keys=True)
        if signature in seen:
            continue
        seen.add(signature)
        rows.append({"id": effort, "label": effort, "effective": effect,
                     "source": "native_provider_parameters", "selected": reasoning_effort == effort})
    return rows if len(rows) > 1 else []


def _raw_client(llm: Any) -> Any:
    return llm._delegate if isinstance(llm, SessionBoundLLM) else llm


def _effort(llm: Any) -> str | None:
    client = _raw_client(llm)
    for attribute in ("raccoon_thinking_level", "reasoning_effort"):
        value = getattr(client, attribute, None)
        if isinstance(value, str):
            return value
    return None


@dataclass(frozen=True)
class InvocationModelBinding:
    llm: Any
    thinking_enabled: bool
    default_thinking_enabled: bool

    def snapshot(self) -> dict[str, Any]:
        provider = getattr(self.llm, "provider", None)
        provider = getattr(provider, "value", provider)
        limits = {name: value if type(value := getattr(self.llm, name, None)) is int and value > 0 else None
                  for name in ("context_window", "max_output_tokens")}
        return {"model": str(getattr(self.llm, "model", "") or ""),
                "provider": provider if isinstance(provider, str) else None,
                **limits,
                "effort": _effort(self.llm), "thinking_enabled": self.thinking_enabled,
                "default_thinking_enabled": self.default_thinking_enabled}


_current_binding: ContextVar[InvocationModelBinding | None] = ContextVar("invocation_model_binding", default=None)


def current_invocation_model_binding() -> InvocationModelBinding | None:
    return _current_binding.get()


@contextmanager
def bind_invocation_model_context(binding: InvocationModelBinding | None):
    token = _current_binding.set(binding)
    try:
        yield
    finally:
        _current_binding.reset(token)


class InvocationModelEvents:
    def __init__(self, events, binding: InvocationModelBinding):
        self.events, self.binding = events.__aiter__(), binding

    def __aiter__(self):
        return self

    async def __anext__(self):
        with bind_invocation_model_context(self.binding):
            return await self.events.__anext__()

    async def aclose(self):
        if close := getattr(self.events, "aclose", None):
            with bind_invocation_model_context(self.binding):
                await close()


def bind_invocation_model(
    llm: Any, *, model: str | None = None, effort: str | None = None,
    thinking_enabled: bool = False, default_thinking_enabled: bool | None = None,
    tools: Sequence[Any] = (),
) -> InvocationModelBinding:
    current = str(getattr(llm, "model", "") or "")
    if model is not None and not isinstance(model, str):
        raise ValueError("Invocation model must be a model ID or null")
    requested = current if model is None else model.strip()
    candidates = getattr(llm, "auto_model_candidates", ()) or ()
    candidate = next((item for item in candidates if isinstance(item, dict) and item.get("model") == requested), None)
    if requested != current and candidate is None:
        raise ValueError(f"Model '{requested}' is outside the current binding and host-authorized automatic model pool")
    selected = llm
    clone = getattr(llm, "for_model", None)
    if callable(clone) and requested and (model is not None or effort is not None):
        output = candidate.get("maxTokens") if requested != current and candidate is not None else None
        selected = clone(requested, max_output_tokens=output)
        if isinstance(selected, SessionBoundLLM):
            selected.set_auto_model_candidates(candidates)
        if requested != current and candidate is not None and type(candidate.get("contextWindow")) is int:
            selected.context_window = candidate["contextWindow"]
    elif requested != current:
        raise ValueError("Configured LLM does not support invocation-local model selection")
    default_thinking = thinking_enabled if default_thinking_enabled is None else default_thinking_enabled
    if effort is None:
        return InvocationModelBinding(selected, thinking_enabled, default_thinking)
    if not isinstance(effort, str) or not effort:
        raise ValueError("Invocation effort must be a nonempty string or null")
    bind_policy = getattr(selected, "with_reasoning_policy", None)
    if not callable(bind_policy):
        raise ValueError("Configured LLM does not support invocation-local effort selection")
    if effort == "default":
        return InvocationModelBinding(bind_policy(), default_thinking, default_thinking)
    client = _raw_client(selected)
    if not isinstance(client, LLMClient):
        raise ValueError("Configured LLM does not expose validated effort capabilities")
    capability = normalize_raccoon_thinking(getattr(client._client, "raccoon_thinking_models", {}).get(client.model))
    options = {choice["id"]: choice for choice in effort_choices(client, tools, capability=capability)}
    if effort not in options:
        raise ValueError(f"Effort '{effort}' is unavailable for {client.model}: {', '.join(options) or 'no declared effort controls'}")
    if options[effort]["source"] == "raccoon_catalog":
        selected, enabled = bind_policy(raccoon_thinking_level=effort), effort != "off"
    else:
        selected, enabled = bind_policy(reasoning_effort=effort), effort != "fast"
    return InvocationModelBinding(selected, enabled, default_thinking)
