"""Invocation-local tool ceilings, inherited without granting permission."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .tools.tool_rules import ToolRule, matches_tool_name, matching_tool_rule, parse_tool_rules


@dataclass(frozen=True, slots=True)
class _RuleGroup:
    workspace: Path
    rules: tuple[ToolRule, ...]


@dataclass(frozen=True, slots=True)
class InvocationCapabilities:
    """Every rule group must admit a call; an empty group admits no tools."""

    groups: tuple[_RuleGroup, ...] = ()

    @classmethod
    def from_rules(
        cls, workspace: str | Path, rules: tuple[str, ...] | list[str] | None,
    ) -> InvocationCapabilities:
        if rules is None:
            return cls()
        if not isinstance(rules, (tuple, list)) or any(not isinstance(rule, str) for rule in rules):
            raise ValueError("Capability rules must be a string sequence or None")
        return cls((_RuleGroup(Path(workspace).resolve(), parse_tool_rules(rules)),))

    def intersect(self, other: InvocationCapabilities) -> InvocationCapabilities:
        return InvocationCapabilities(tuple(dict.fromkeys((*self.groups, *other.groups))))

    def allows_tool(self, tool: Any) -> bool:
        return all(any(matches_tool_name(rule, tool) for rule in group.rules) for group in self.groups)

    def allows_transport(self, tool: Any, candidates: Iterable[Any]) -> bool:
        return is_invocation_transport(tool) and any(
            not is_invocation_transport(target) and self.allows_tool(target) for target in candidates
        )

    def check_invocation(self, tool: Any, arguments: Mapping[str, Any]) -> str | None:
        # Exposure owns the actual target intersection. These native entrypoints
        # only discover or route it; resolved targets still pass this gate.
        if is_invocation_transport(tool) and all(group.rules for group in self.groups):
            return None
        for group in self.groups:
            if matching_tool_rule(tool, arguments, group.workspace, group.rules) is None:
                return (
                    f"INVOCATION_CAPABILITY_DENIED: Tool '{tool.name}' is outside "
                    "this invocation's allowed-tools ceiling."
                )
        return None

    def snapshot(self) -> dict[str, Any]:
        return {"schemaVersion": 1, "groups": [
            {"workspace": str(group.workspace), "rules": [rule.text for rule in group.rules]}
            for group in self.groups
        ]}

    @classmethod
    def from_snapshot(cls, value: Mapping[str, Any]) -> InvocationCapabilities:
        if (not isinstance(value, Mapping) or set(value) != {"schemaVersion", "groups"}
                or type(value["schemaVersion"]) is not int or value["schemaVersion"] != 1
                or not isinstance(value["groups"], list)):
            raise ValueError("Invalid invocation capability snapshot")
        groups = []
        for group in value["groups"]:
            if (not isinstance(group, dict) or set(group) != {"workspace", "rules"}
                    or not isinstance(group["workspace"], str)
                    or not Path(group["workspace"]).is_absolute()
                    or not isinstance(group["rules"], list)
                    or any(not isinstance(rule, str) for rule in group["rules"])):
                raise ValueError("Invalid invocation capability rule group")
            groups.append(_RuleGroup(Path(group["workspace"]), parse_tool_rules(group["rules"])))
        return cls(tuple(groups))


def is_invocation_transport(tool: Any) -> bool:
    from .tools.mcp_tool_search import ToolSearchTool
    from .tools.tool_call_tool import CallTool

    return type(tool) in (ToolSearchTool, CallTool)


_current: ContextVar[InvocationCapabilities] = ContextVar(
    "invocation_capabilities", default=InvocationCapabilities(),
)


def current_invocation_capabilities() -> InvocationCapabilities:
    return _current.get()


@contextmanager
def bind_invocation_capabilities(capabilities: InvocationCapabilities | None):
    """Narrow the caller's scope and restore it before returning to its host."""
    effective = _current.get().intersect(capabilities or InvocationCapabilities())
    token = _current.set(effective)
    try:
        yield effective
    finally:
        _current.reset(token)


class InvocationCapabilityEvents:
    """Bind each iterator operation, including closure from a different task."""

    def __init__(self, events, capabilities: InvocationCapabilities):
        self.events = events.__aiter__()
        self.capabilities = _current.get().intersect(capabilities)

    def __aiter__(self):
        return self

    async def __anext__(self):
        with bind_invocation_capabilities(self.capabilities):
            return await self.events.__anext__()

    async def aclose(self):
        if close := getattr(self.events, "aclose", None):
            with bind_invocation_capabilities(self.capabilities):
                await close()
