"""解析工具规则并匹配已注册的工具及其调用参数。"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlsplit


_ALIASES = {
    "bash": ("bash", "bash_output", "bash_kill"),
    "read": ("read_file",),
    "write": ("write_file",),
    "edit": ("edit_file", "append_file"),
    "grep": ("grep",),
    "glob": ("glob",),
    "websearch": ("web_search",),
    "webfetch": ("web_extract",),
    "task": ("sub_agent",),
    "todowrite": ("todo_write",),
}
_PATH_TOOLS = {"read_file", "write_file", "edit_file", "append_file"}
_RULE = re.compile(r"([^\s,()]+)(?:\((.*)\))?", re.DOTALL)
_DOMAIN = re.compile(r"domain:([a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.?)")


@dataclass(frozen=True, slots=True)
class ToolRule:
    text: str
    names: tuple[str, ...]
    specifier: str | None

    def matches_name(
        self, name: str, *, server: str | None = None, remote: str | None = None,
    ) -> bool:
        if name in self.names:
            return True
        if not server:
            return False
        server_name = f"mcp__{server}"
        return server_name in self.names or (
            remote is not None and f"{server_name}__{remote}" in self.names
        )

    def matches(
        self, name: str, arguments: Mapping[str, Any], workspace: Path, *,
        server: str | None = None, remote: str | None = None,
    ) -> bool:
        if not self.matches_name(name, server=server, remote=remote):
            return False
        specifier = self.specifier
        if specifier is None:
            return True
        if name == "bash":
            command = arguments.get("command")
            if not isinstance(command, str):
                return False
            if not specifier.endswith(":*"):
                return command == specifier
            prefix = specifier[:-2]
            return command == prefix or (
                command.startswith(prefix) and command[len(prefix)].isspace()
            )
        if name in _PATH_TOOLS:
            raw_path = arguments.get("path")
            if not isinstance(raw_path, str) or not raw_path:
                return False
            try:
                root = workspace.resolve()
                path = (root / Path(raw_path).expanduser()).resolve()
                pattern = Path(specifier).expanduser()
            except (OSError, RuntimeError, ValueError):
                return False
            if not pattern.is_absolute() and path.is_relative_to(root):
                path = path.relative_to(root)
            return fnmatch(path.as_posix(), pattern.as_posix())
        if name == "web_extract":
            url = arguments.get("url")
            if not isinstance(url, str):
                return False
            try:
                hostname = urlsplit(url).hostname
            except ValueError:
                return False
            return hostname is not None and hostname.rstrip(".") == specifier[7:].lower().rstrip(".")
        return False


def _split_rules(value: str) -> Iterable[str]:
    depth = start = 0
    for index, character in enumerate(value):
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth < 0:
                break
            if depth == 0 and index + 1 < len(value):
                following = value[index + 1]
                if not (following.isspace() or following == ","):
                    raise ValueError(f"Missing separator after tool rule: {value!r}")
        elif depth == 0 and (character.isspace() or character == ","):
            if index > start:
                yield value[start:index]
            start = index + 1
    if depth:
        raise ValueError(f"Unbalanced parentheses in tool rules: {value!r}")
    if start < len(value):
        yield value[start:]


def parse_tool_rules(values: Iterable[str]) -> tuple[ToolRule, ...]:
    rules = []
    for value in values:
        if not value.strip(" ,\t\r\n\v\f"):
            raise ValueError("Tool rule name cannot be empty")
        for text in _split_rules(value):
            match = _RULE.fullmatch(text)
            if match is None:
                raise ValueError(f"Invalid tool rule: {text!r}")
            name, specifier = match.groups()
            names = _ALIASES.get(name.lower(), (name,))
            if specifier is not None:
                supported = (
                    names[0] in _PATH_TOOLS
                    or (names[0] == "bash" and (
                        not specifier.endswith(":*") or specifier[:-2].strip()
                    ))
                    or (names[0] == "web_extract" and _DOMAIN.fullmatch(specifier))
                )
                if not specifier.strip() or not supported:
                    raise ValueError(f"Unsupported specifier in tool rule: {text!r}")
            rules.append(ToolRule(text, names, specifier))
    return tuple(rules)


def matches_tool_name(rule: ToolRule, tool: Any) -> bool:
    return rule.matches_name(
        tool.name, server=getattr(tool, "server_name", None),
        remote=getattr(tool, "remote_name", None),
    )


def tool_is_hidden(tool: Any, denied: Iterable[ToolRule]) -> bool:
    return any(rule.specifier is None and matches_tool_name(rule, tool) for rule in denied)


def matching_tool_rule(
    tool: Any, arguments: Mapping[str, Any], workspace: Path, rules: Iterable[ToolRule],
) -> ToolRule | None:
    return next((rule for rule in rules if rule.matches(
        tool.name, arguments, workspace, server=getattr(tool, "server_name", None),
        remote=getattr(tool, "remote_name", None),
    )), None)
