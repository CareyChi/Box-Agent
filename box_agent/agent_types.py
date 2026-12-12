"""Frozen Agent definitions and inherited policy for local child runs."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class AgentTypeDefinition:
    name: str
    description: str
    instructions: str
    model: str | None
    effort: str | None
    permission_mode: str | None
    tools: tuple[str, ...] | None
    mcp_servers: tuple[str, ...] | None
    skills: tuple[str, ...] | None
    execution_profile: str | None
    auto_compact: bool | None
    compact_threshold: float | None
    declared_fields: tuple[str, ...]
    extends_chain: tuple[str, ...]
    sources: tuple[tuple[str, str, str], ...]
    revision: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> AgentTypeDefinition:
        values = dict(value)
        for key in ("tools", "mcp_servers", "skills"):
            if values[key] is not None:
                values[key] = tuple(values[key])
        for key in ("declared_fields", "extends_chain"):
            values[key] = tuple(values[key])
        values["sources"] = tuple(tuple(source) for source in values["sources"])
        return cls(**values)


@dataclass(frozen=True)
class ChildParentPolicy:
    thinking_enabled: bool = False
    default_thinking_enabled: bool = False
    execution_profile: str = "standard"
    auto_compact: bool = True
    compact_threshold: float | None = None
