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
        if name == "bash":
            return _match_bash(arguments.get("command"), (self,), deny=False) is not None
        if specifier is None:
            return True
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


def _split_commands(command: str) -> list[tuple[int, int]] | None:
    """用栈保存外层命令和引号，嵌套替换只记录区间，不复制整段文本。"""
    parts = []
    stack = []
    quote = closing = ""
    start = i = 0

    def finish(end: int) -> None:
        left = start
        while left < end and command[left].isspace():
            left += 1
        while end > left and command[end - 1].isspace():
            end -= 1
        if left < end:
            parts.append((left, end))

    while i < len(command):
        ch = command[i]
        if ch == "\\" and quote != "'":
            i += 2
            continue
        if ch == quote:
            quote = ""
        elif not quote and ch in "'\"":
            quote = ch
        elif not quote and ch == closing:
            finish(i)
            outer_start, quote, closing = stack.pop()
            start = i + 1 if outer_start is None else outer_start
        elif quote != "'" and (
            ch == "`" or command.startswith("$(", i)
            or (not quote and command.startswith(("<(", ">("), i))
        ):
            stack.append((start, quote, closing))
            quote = ""
            closing = "`" if ch == "`" else ")"
            i += 1 if ch == "`" else 2
            start = i
            continue
        elif not quote and ch == "(":
            finish(i)
            stack.append((None, quote, closing))
            closing = ")"
            start = i + 1
        elif not quote and ch == ")":
            return None
        elif not quote and ch in ";&|\n":
            finish(i)
            start = i + 1
        i += 1
    if quote or stack or i > len(command):
        return None
    finish(i)
    return parts


def _match_bash(
    command: Any, rules: tuple[ToolRule, ...], *, deny: bool,
) -> ToolRule | None:
    if not rules:
        return None
    whole = next((rule for rule in rules if rule.specifier is None), None)
    if not isinstance(command, str):
        return whole if deny else None
    parts = _split_commands(command)
    if whole:
        return whole if deny or parts else None
    if parts is None:
        if not deny:
            return None
        parts = [(0, len(command))]

    def matches(rule: ToolRule, span: tuple[int, int]) -> bool:
        spec = rule.specifier
        assert spec is not None
        if not spec.endswith(":*"):
            return command[span[0]:span[1]] == spec if deny else parts == [(0, len(command))] and command == spec
        left, right = span
        prefix = spec[:-2]
        end = left + len(prefix)
        return command.startswith(prefix, left, right) and (
            end == right or command[end].isspace()
        )

    if deny:
        return next((r for r in rules if any(matches(r, p) for p in parts)), None)
    first = None
    for part in parts:
        hit = next((r for r in rules if matches(r, part)), None)
        if hit is None:
            return None
        first = first or hit
    return first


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
    if tool.name == "bash":
        applicable = tuple(rule for rule in rules if matches_tool_name(rule, tool))
        return _match_bash(arguments.get("command"), applicable, deny=False)
    return next((rule for rule in rules if rule.matches(
        tool.name, arguments, workspace, server=getattr(tool, "server_name", None),
        remote=getattr(tool, "remote_name", None),
    )), None)


def matching_denied_tool_rule(
    tool: Any, arguments: Mapping[str, Any], workspace: Path, rules: Iterable[ToolRule],
) -> ToolRule | None:
    if tool.name == "bash":
        applicable = tuple(rule for rule in rules if matches_tool_name(rule, tool))
        return _match_bash(arguments.get("command"), applicable, deny=True)
    return matching_tool_rule(tool, arguments, workspace, rules)
