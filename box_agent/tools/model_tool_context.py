"""Turn-scoped model capabilities available to model-invoked tools."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import TypeVar


@dataclass(frozen=True, slots=True)
class ModelToolContext:
    model: str
    max_output_tokens: int
    session_id: str = ""
    turn_id: str = ""


@dataclass(frozen=True, slots=True)
class ToolTurnContext:
    session_id: str
    turn_id: str
    is_subagent: bool = False


_CURRENT_MODEL_TOOL_CONTEXT: ContextVar[ModelToolContext | None] = ContextVar(
    "box_agent_model_tool_context",
    default=None,
)
_CURRENT_TOOL_LLM: ContextVar[object | None] = ContextVar("box_agent_tool_llm", default=None)
_CURRENT_TOOL_TURN_CONTEXT: ContextVar[ToolTurnContext | None] = ContextVar("box_agent_tool_turn_context", default=None)

_EventT = TypeVar("_EventT")


def current_model_tool_context() -> ModelToolContext | None:
    return _CURRENT_MODEL_TOOL_CONTEXT.get()


def current_tool_llm() -> object | None:
    """Return the model driving this loop, including a delegated or overridden model."""
    return _CURRENT_TOOL_LLM.get()


def current_tool_turn_context() -> ToolTurnContext | None:
    identity = _CURRENT_TOOL_TURN_CONTEXT.get()
    if identity is not None:
        return identity
    model = current_model_tool_context()
    return ToolTurnContext(model.session_id, model.turn_id) if model is not None else None


def set_model_tool_context(
    *,
    model: object,
    max_output_tokens: object,
    session_id: str = "",
    turn_id: str = "",
) -> Token[ModelToolContext | None]:
    normalized_model = model.strip() if isinstance(model, str) else ""
    normalized_max_tokens = (
        max_output_tokens
        if isinstance(max_output_tokens, int)
        and not isinstance(max_output_tokens, bool)
        and max_output_tokens > 0
        else 0
    )
    context = (
        ModelToolContext(
            model=normalized_model,
            max_output_tokens=normalized_max_tokens,
            session_id=session_id.strip(),
            turn_id=turn_id,
        )
        if normalized_model and normalized_max_tokens
        else None
    )
    return _CURRENT_MODEL_TOOL_CONTEXT.set(context)


def reset_model_tool_context(token: Token[ModelToolContext | None]) -> None:
    _CURRENT_MODEL_TOOL_CONTEXT.reset(token)


class _ScopedModelToolIterator(AsyncIterator[_EventT]):
    def __init__(
        self,
        events: AsyncIterator[_EventT],
        *,
        model: object,
        max_output_tokens: object,
        session_id: str = "",
        turn_id: str = "",
        llm: object | None = None,
        is_subagent: bool = False,
    ) -> None:
        self._events = events.__aiter__()
        self._model = model
        self._max_output_tokens = max_output_tokens
        self._session_id = session_id
        self._turn_id = turn_id
        self._llm = llm
        self._is_subagent = is_subagent

    def __aiter__(self) -> "_ScopedModelToolIterator[_EventT]":
        return self

    @contextmanager
    def _bind(self):
        identity_token = _CURRENT_TOOL_TURN_CONTEXT.set(
            ToolTurnContext(self._session_id, self._turn_id, self._is_subagent),
        )
        llm_token = _CURRENT_TOOL_LLM.set(self._llm)
        try:
            token = set_model_tool_context(
                model=self._model,
                max_output_tokens=self._max_output_tokens,
                session_id=self._session_id,
                turn_id=self._turn_id,
            )
            try:
                yield
            finally:
                reset_model_tool_context(token)
        finally:
            _CURRENT_TOOL_LLM.reset(llm_token)
            _CURRENT_TOOL_TURN_CONTEXT.reset(identity_token)

    async def __anext__(self) -> _EventT:
        with self._bind():
            return await self._events.__anext__()

    async def aclose(self) -> None:
        close = getattr(self._events, "aclose", None)
        if callable(close):
            with self._bind():
                await close()


def scoped_model_tool_context(
    events: AsyncIterator[_EventT],
    *,
    model: object,
    max_output_tokens: object,
    session_id: str = "",
    turn_id: str = "",
    llm: object | None = None,
    is_subagent: bool = False,
) -> AsyncIterator[_EventT]:
    return _ScopedModelToolIterator(
        events,
        model=model,
        max_output_tokens=max_output_tokens,
        session_id=session_id,
        turn_id=turn_id,
        llm=llm,
        is_subagent=is_subagent,
    )


__all__ = [
    "ModelToolContext",
    "ToolTurnContext",
    "current_model_tool_context",
    "current_tool_llm",
    "current_tool_turn_context",
    "reset_model_tool_context",
    "scoped_model_tool_context",
    "set_model_tool_context",
]
