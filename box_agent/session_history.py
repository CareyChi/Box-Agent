"""Revision-aware navigation over a session's append-only event log."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .agent import Agent


def prompt_fingerprint(prompt: Any, context: dict[str, Any] | None = None) -> str:
    value = [block if isinstance(block, dict) else block.model_dump(mode="json")
             for block in prompt]
    # Keep the exact old hash for old/no-context requests and persisted revisions.
    if context:
        value = {"prompt": value, "input_context_v1": context}
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def effective_events(
    events: list[dict[str, Any]], *, checkpoint: Callable[[], None] | None = None,
) -> list[dict[str, Any]]:
    """Resolve rewinds without importing events from a discarded future."""
    active: list[dict[str, Any]] = []
    for event in events:
        if checkpoint is not None:
            checkpoint()
        if event["type"] == "history/revise":
            if not all(isinstance(event["data"].get(key), str) and event["data"][key]
                       for key in ("revision_id", "previous_revision_id", "turn_id")):
                raise ValueError("invalid history revision identity")
            cutoff = event["data"].get("restore_through_seq")
            if type(cutoff) is not int or cutoff < -1 or cutoff >= event["seq"]:
                raise ValueError("invalid history revision boundary")
            if cutoff == -1:
                active.clear()
            else:
                index = next((i for i, item in enumerate(active) if item["seq"] == cutoff), None)
                if index is None:
                    raise ValueError("history revision references discarded events")
                del active[index + 1:]
        active.append(event)
    return active


def current_revision(events: list[dict[str, Any]]) -> str:
    return next((event["data"]["revision_id"] for event in reversed(events)
                 if event["type"] == "history/revise"), "initial")


def is_code_restore_fact(event: dict[str, Any], operation_id: str) -> bool:
    data = event["data"]
    fact = data.get("code_checkpoint_restore")
    if not isinstance(fact, dict) or fact.get("operation_id") != operation_id:
        return False
    if event["type"] == "history/revise":
        return fact.get("mode") == "both" and data.get("revision_id") == operation_id
    return (event["type"] == "user/message" and data.get("source") == "runtime"
            and data.get("name") == "file_restore" and fact.get("mode") == "code")


def revision_request(
    events: list[dict[str, Any]], *, target_turn_id: str, turn_id: str,
    expected_revision_id: str, fingerprint: str,
) -> dict[str, Any]:
    """Validate an edit against an exact host-message boundary, or its retry."""
    if not all(isinstance(value, str) and value.strip() and len(value) <= 512
               for value in (target_turn_id, turn_id, expected_revision_id)):
        raise ValueError("INVALID_HISTORY_REVISION")
    prior = next((event for event in events if event["type"] == "history/revise"
                  and event["data"].get("turn_id") == turn_id), None)
    if prior is not None:
        if (prior["data"].get("target_turn_id") != target_turn_id
                or prior["data"].get("previous_revision_id") != expected_revision_id
                or prior["data"].get("prompt_fingerprint") != fingerprint):
            raise ValueError("HISTORY_REVISION_IDEMPOTENCY_CONFLICT")
        if current_revision(events) != prior["data"]["revision_id"]:
            raise ValueError("HISTORY_REVISION_CONFLICT")
        return prior["data"]
    if current_revision(events) != expected_revision_id:
        raise ValueError("HISTORY_REVISION_CONFLICT")
    bindings = [event for event in effective_events(events)
                if event["type"] == "turn/binding"
                and event["data"].get("turn_id") == target_turn_id]
    if len(bindings) != 1:
        raise ValueError("HISTORY_ANCHOR_UNAVAILABLE")
    return {
        "revision_id": turn_id,
        "previous_revision_id": expected_revision_id,
        "restore_through_seq": bindings[0]["seq"] - 1,
        "target_turn_id": target_turn_id,
        "turn_id": turn_id,
        "prompt_fingerprint": fingerprint,
    }


@dataclass
class PreparedHistoryRevision:
    revision: dict[str, Any]
    projection: Any
    repaired: list
    changed: bool
    on_activated: Callable[[], None] | None = None


async def prepare_agent_history_revision(agent: Agent, revision: dict[str, Any]) -> PreparedHistoryRevision:
    """Validate the entire target before a caller starts its file transaction."""
    from .kernel.tool_messages import (
        InvalidToolHistory, _sanitize_dangling_tool_calls, validate_tool_history,
    )
    from .session_log import run_session_write
    from .skill_runtime import SkillRuntime

    log = agent.session_log
    if log is None:
        raise ValueError("HISTORY_LOG_UNAVAILABLE")
    projection = await run_session_write(log, log.replay, through_seq=revision["restore_through_seq"])
    original = projection.messages
    repaired = list(original)
    _sanitize_dangling_tool_calls(repaired, fill_missing=False)
    try:
        validate_tool_history(repaired)
    except InvalidToolHistory as exc:
        raise ValueError("HISTORY_TOOL_PAIR_INVALID") from exc
    # Validate references before changing the durable or live session.
    candidate = SkillRuntime(
        agent.skill_runtime.loader, session_log=log,
        allow_partial_restore=agent.skill_runtime.allow_partial_restore,
    )
    await candidate.arestore_records(projection.skills)
    return PreparedHistoryRevision(dict(revision), projection, repaired, repaired != original)


def commit_history_revision(log, prepared: PreparedHistoryRevision) -> None:
    revision = prepared.revision
    existing = any(event["type"] == "history/revise"
                   and event["data"].get("turn_id") == revision["turn_id"] for event in log.events)
    if not existing:
        log.append("history/revise", revision)
        if prepared.changed:
            log.replace_surface(prepared.repaired, turn=log.next_turn_number(), step=0)
        log.flush()


def activate_agent_history_revision(agent: Agent, prepared: PreparedHistoryRevision) -> None:
    from .session_projection import SessionProjection
    projection = prepared.projection
    if prepared.changed:
        projection = SessionProjection(prepared.repaired, projection.goal, projection.plan, projection.todos,
                                       projection.skills, projection.images, projection.model_round)
    agent.skill_runtime.clear_references()
    agent.restore_session_projection(projection)
    if prepared.on_activated is not None:
        prepared.on_activated()


async def revise_agent_history(
    agent: Agent, revision: dict[str, Any], *, cancelled: Callable[[], bool] | None = None,
    on_activated: Callable[[], None] | None = None,
) -> None:
    """Commit a checked prefix and restore the same live Agent from that prefix."""
    from .session_log import run_session_write
    prepared = await prepare_agent_history_revision(agent, revision)
    prepared.on_activated = on_activated

    def commit_revision():
        if cancelled is not None and cancelled():
            raise ValueError("HISTORY_CANCELLED")
        commit_history_revision(agent.session_log, prepared)
        activate_agent_history_revision(agent, prepared)

    await run_session_write(agent.session_log, commit_revision)


def rewind_revision(events: list[dict[str, Any]], turns: int, revision_id: str) -> dict[str, Any]:
    if type(turns) is not int or turns < 1:
        raise ValueError("Rewind turns must be positive")
    active = effective_events(events)
    starts = [event for event in active if event["type"] == "turn/start"]
    if turns > len(starts):
        raise ValueError(f"Only {len(starts)} turns are available to rewind")
    target = starts[-turns]
    target_index = active.index(target)
    previous_end = next((index for index in reversed(range(target_index))
                         if active[index]["type"] == "turn/end"), -1)
    target_index = next((index for index in range(previous_end + 1, target_index)
                         if active[index]["type"] == "turn/binding"
                         or active[index]["type"] == "user/message"
                         and active[index]["data"].get("source", "user") == "user"), target_index)
    cutoff = active[target_index - 1]["seq"] if target_index else -1
    return {"revision_id": revision_id, "previous_revision_id": current_revision(events),
            "restore_through_seq": cutoff, "target_turn_id": str(target["data"].get("turn", "")),
            "turn_id": revision_id, "prompt_fingerprint": "", "reason": "cli-rewind"}
