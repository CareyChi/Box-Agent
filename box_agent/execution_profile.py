"""Execution-policy profile shared by host adapters and orchestration."""

from __future__ import annotations

from collections.abc import Collection
from typing import Final, Literal, cast

from .schema import Message

ExecutionProfile = Literal["fast", "standard", "deep"]

DEFAULT_EXECUTION_PROFILE: Final[ExecutionProfile] = "standard"
FAST_OPTIONAL_SKILLS: Final[frozenset[str]] = frozenset({"research-synthesis"})

EXECUTION_INSTRUCTIONS = {
    "fast": (
        "Use targeted searches and existing evidence to complete the task efficiently. "
        "Keep tool output bounded and avoid broad optional research unless the user requests it. "
        "Retain the checks needed to establish that the requested change works."
    ),
    "deep": (
        "Investigate the relevant dependencies, alternatives and failure cases before committing to an approach. "
        "Verify the requested behavior with appropriate evidence, including important failure paths. "
        "Explain material tradeoffs and remaining uncertainty in the final result."
    ),
    "standard": "Use the normal task-appropriate investigation and verification strategy.",
}


def restore_policy_context(
    history: list[Message], required: tuple[Message, ...], *, compacted: bool = False,
) -> list[Message]:
    restored = list(history)
    for control in required:
        latest = next((message for message in reversed(restored)
                       if (message.role, message.source, message.name)
                       == (control.role, control.source, control.name)), None)
        if latest is None or latest.content != control.content:
            restored.append(control.model_copy(update={"compaction_node": "appended"} if compacted else {}))
    return restored


def normalize_execution_profile(value: object) -> ExecutionProfile:
    """Normalize host metadata without changing legacy session behavior."""
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"fast", "standard", "deep"}:
            return cast(ExecutionProfile, normalized)
    return DEFAULT_EXECUTION_PROFILE


def is_skill_blocked(
    name: str,
    blocked_skill_names: Collection[str],
    explicitly_allowed_skill_names: Collection[str] | None = None,
) -> bool:
    """Apply the same execution-policy gate to discovery and reading."""
    return name in blocked_skill_names and name not in (explicitly_allowed_skill_names or ())
