"""Read custom task commands and freeze one literal invocation before acceptance."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any

import yaml

from .api.input import UserInput
from .session_log import run_session_io
from .terminal_commands import COMMANDS
from .tools.tool_rules import parse_tool_rules
from .user_paths import box_agent_home


MAX_COMMAND_BYTES = 64 * 1024
MAX_COMMAND_FILES = 256
MAX_COMMAND_EXPANSION_BYTES = 1024 * 1024
_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]*")
_INVOCATION = re.compile(r"\A\s*/(?P<name>[a-zA-Z0-9][a-zA-Z0-9._-]*)(?=\s|\Z)")
_FIELDS = frozenset({"name", "description", "argument-hint", "allowed-tools", "model"})


class CommandError(ValueError):
    def __init__(self, code: str, message: str, *, diagnostics=()):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.diagnostics = tuple(diagnostics)


@dataclass(frozen=True, slots=True)
class CommandDiagnostic:
    name: str
    scope: str
    path: str
    code: str
    message: str
    revision: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "source": {"scope": self.scope, "path": self.path},
                "revision": self.revision, "code": self.code, "message": self.message}


@dataclass(frozen=True, slots=True)
class CommandDefinition:
    name: str
    description: str
    argument_hint: str
    source: str
    source_path: str
    revision: str
    body: str
    allowed_tools: tuple[str, ...] | None = None
    model: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "argumentHint": self.argument_hint,
                "source": {"scope": self.source, "path": self.source_path},
                "revision": self.revision, "diagnostics": []}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _input(value: Mapping[str, Any]) -> UserInput:
    if (not isinstance(value, Mapping) or set(value) != {"blocks", "context", "input_id"}
            or not isinstance(value["blocks"], list)):
        raise ValueError("Invalid command input snapshot")
    return UserInput(tuple(value["blocks"]), value["context"], value["input_id"])


@dataclass(frozen=True, slots=True)
class CommandInvocation:
    """Owned JSON copies retain ordered blocks without sharing mutable request data."""

    name: str
    source: str
    source_path: str
    revision: str
    original_fingerprint: str
    model: str | None
    allowed_tools: tuple[str, ...] | None
    _original_json: str = field(repr=False)
    _expanded_json: str = field(repr=False)

    @property
    def original_input(self) -> UserInput:
        return _input(json.loads(self._original_json))

    @property
    def expanded_input(self) -> UserInput:
        return _input(json.loads(self._expanded_json))

    @property
    def expanded_text(self) -> str:
        return self.expanded_input.user_text

    @property
    def requires_new_turn(self) -> bool:
        return self.model is not None or self.allowed_tools is not None

    def snapshot(self) -> dict[str, Any]:
        return {"schemaVersion": 1, "name": self.name,
                "source": {"scope": self.source, "path": self.source_path},
                "revision": self.revision, "originalFingerprint": self.original_fingerprint,
                "originalInput": json.loads(self._original_json),
                "expandedInput": json.loads(self._expanded_json),
                "model": self.model,
                "allowedTools": list(self.allowed_tools) if self.allowed_tools is not None else None}

    @classmethod
    def from_snapshot(cls, value: Mapping[str, Any]) -> CommandInvocation:
        keys = {"schemaVersion", "name", "source", "revision", "originalFingerprint",
                "originalInput", "expandedInput", "model", "allowedTools"}
        if (not isinstance(value, Mapping) or set(value) != keys
                or type(value["schemaVersion"]) is not int or value["schemaVersion"] != 1):
            raise ValueError("Invalid command invocation snapshot")
        name, source = value["name"], value["source"]
        if (not isinstance(name, str) or _NAME.fullmatch(name) is None or name != name.casefold()
                or not isinstance(source, dict) or set(source) != {"scope", "path"}
                or not isinstance(source["scope"], str) or source["scope"] not in {"user", "project"}
                or not isinstance(source["path"], str)
                or not isinstance(value["revision"], str)
                or re.fullmatch(r"[0-9a-f]{64}", value["revision"]) is None
                or value["model"] is not None and (
                    not isinstance(value["model"], str) or not value["model"].strip())
                or value["allowedTools"] is not None and (
                    not isinstance(value["allowedTools"], list)
                    or any(not isinstance(rule, str) for rule in value["allowedTools"]))):
            raise ValueError("Invalid command invocation fields")
        original, expanded = _input(value["originalInput"]), _input(value["expandedInput"])
        if (original.fingerprint() != value["originalFingerprint"]
                or not original.blocks or original.blocks[0]["type"] != "text"
                or not expanded.blocks or expanded.blocks[0]["type"] != "text"
                or original.blocks[1:] != expanded.blocks[1:]
                or original.context != expanded.context or original.input_id != expanded.input_id
                or len(expanded.blocks[0]["text"].encode("utf-8")) > MAX_COMMAND_EXPANSION_BYTES):
            raise ValueError("Command invocation input identity changed")
        invocation = _INVOCATION.match(original.blocks[0]["text"])
        if invocation is None or invocation.group("name").casefold() != name:
            raise ValueError("Command invocation name does not match its original input")
        rules = value["allowedTools"]
        parsed = None if rules is None else tuple(rule.text for rule in parse_tool_rules(rules))
        return cls(name, source["scope"], source["path"], value["revision"],
                   value["originalFingerprint"], value["model"], parsed,
                   _json(original.to_dict()), _json(expanded.to_dict()))


@dataclass(frozen=True, slots=True)
class CommandCatalog:
    definitions: tuple[CommandDefinition, ...]
    diagnostics: tuple[CommandDiagnostic, ...] = ()
    blocked_names: frozenset[str] = frozenset()
    passthrough_names: frozenset[str] = frozenset()

    def list(self) -> dict[str, Any]:
        return {"commands": [definition.to_dict() for definition in self.definitions],
                "diagnostics": [diagnostic.to_dict() for diagnostic in self.diagnostics]}

    def resolve(self, value: str | UserInput, *, active: bool = False) -> CommandInvocation | None:
        original = UserInput.text(value) if isinstance(value, str) else value
        if not isinstance(original, UserInput):
            raise TypeError("Command input must be a string or UserInput")
        if not original.blocks or original.blocks[0]["type"] != "text":
            return None
        text = original.blocks[0]["text"]
        match = _INVOCATION.match(text)
        if match is None:
            return None
        name = match.group("name").casefold()
        if name in self.passthrough_names:
            return None
        if name in self.blocked_names:
            diagnostics = tuple(diagnostic.to_dict() for diagnostic in self.diagnostics
                                if diagnostic.name.casefold() == name)
            code = ("COMMAND_NAME_CONFLICT" if any(item["code"] == "COMMAND_NAME_CONFLICT"
                                                   for item in diagnostics) else "COMMAND_DEFINITION_INVALID")
            raise CommandError(code, f"Command /{name} is unavailable",
                               diagnostics=diagnostics)
        definition = next((item for item in self.definitions if item.name == name), None)
        if definition is None:
            return None
        if active and (definition.model is not None or definition.allowed_tools is not None):
            raise CommandError("COMMAND_REQUIRES_NEW_TURN", f"Command /{name} requires a new turn")
        tail = text[match.end():]
        if tail:
            tail = tail[2:] if tail.startswith("\r\n") else tail[1:]
        body = definition.body
        occurrences = body.count("$ARGUMENTS")
        expanded_bytes = len(body.encode("utf-8"))
        if occurrences:
            expanded_bytes += occurrences * (len(tail.encode("utf-8")) - len("$ARGUMENTS"))
        elif tail:
            expanded_bytes += len("\n\nArguments:\n") + len(tail.encode("utf-8"))
        if expanded_bytes > MAX_COMMAND_EXPANSION_BYTES:
            raise CommandError("COMMAND_EXPANSION_TOO_LARGE", "Expanded command exceeds 1 MiB of UTF-8 text")
        expanded_text = (body.replace("$ARGUMENTS", tail) if occurrences else
                         body + ("\n\nArguments:\n" + tail if tail else ""))
        blocks = ({**original.blocks[0], "text": expanded_text}, *original.blocks[1:])
        expanded = UserInput(blocks, original.context, original.input_id)
        return CommandInvocation(name, definition.source, definition.source_path, definition.revision,
                                 original.fingerprint(), definition.model, definition.allowed_tools,
                                 _json(original.to_dict()), _json(expanded.to_dict()))


class _UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str):
                raise ValueError("Frontmatter keys must be strings")
            if key in result:
                raise ValueError(f"Repeated frontmatter key: {key}")
            result[key] = self.construct_object(value_node, deep=deep)
        return result


def _frontmatter(text: str) -> tuple[dict[str, Any], str]:
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return {}, text
    end = next((index for index, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if end is None:
        raise ValueError("Frontmatter requires a closing --- line")
    loader = _UniqueLoader("".join(lines[1:end]))
    try:
        node = loader.get_single_node()
        if node is None:
            fields = {}
        elif not isinstance(node, yaml.MappingNode):
            raise ValueError("Frontmatter must be a mapping")
        else:
            fields = loader.construct_document(node)
    finally:
        loader.dispose()
    if fields.keys() - _FIELDS:
        raise ValueError("Unknown frontmatter fields: " + ", ".join(sorted(fields.keys() - _FIELDS)))
    return fields, "".join(lines[end + 1:])


def _parse_definition(path: Path, scope: str) -> CommandDefinition:
    if _NAME.fullmatch(path.stem) is None:
        raise CommandError("COMMAND_NAME_INVALID", "Command filename is not a valid Skill-style name")
    with path.open("rb") as stream:
        raw = stream.read(MAX_COMMAND_BYTES + 1)
    if len(raw) > MAX_COMMAND_BYTES:
        raise CommandError("COMMAND_FILE_TOO_LARGE", f"Command definition exceeds {MAX_COMMAND_BYTES} bytes")
    try:
        fields, body = _frontmatter(raw.decode("utf-8-sig"))
        declared = fields.get("name", path.stem)
        if (not isinstance(declared, str) or _NAME.fullmatch(declared) is None
                or declared.casefold() != path.stem.casefold()):
            raise ValueError("Frontmatter name must match the filename")
        for key in ("description", "argument-hint"):
            if key in fields and not isinstance(fields[key], str):
                raise ValueError(f"{key} must be a string")
        model = fields.get("model")
        if "model" in fields and (not isinstance(model, str) or not model.strip()):
            raise ValueError("model must be a nonempty string")
        allowed = None
        if "allowed-tools" in fields:
            raw_rules = fields["allowed-tools"]
            if isinstance(raw_rules, str):
                raw_rules = [] if raw_rules == "" else [raw_rules]
            if not isinstance(raw_rules, list) or any(not isinstance(rule, str) for rule in raw_rules):
                raise ValueError("allowed-tools must be a string or a string array")
            allowed = tuple(rule.text for rule in parse_tool_rules(raw_rules))
    except (ValueError, yaml.YAMLError, RecursionError) as error:
        message = str(error) if isinstance(error, ValueError) else "Invalid YAML frontmatter"
        raise CommandError("COMMAND_FRONTMATTER_INVALID", message) from error
    return CommandDefinition(path.stem.casefold(), fields.get("description", ""),
                             fields.get("argument-hint", ""), scope, str(path), sha256(raw).hexdigest(),
                             body, allowed, model.strip() if model is not None else None)


def _source(directory: Path, scope: str):
    candidates: dict[str, CommandDefinition | None] = {}
    diagnostics = []
    if not directory.exists():
        return candidates, diagnostics
    try:
        paths = sorted((path for path in directory.iterdir() if path.suffix.casefold() == ".md"
                        and (path.is_file() or path.is_symlink())),
                       key=lambda path: (path.name.casefold(), path.name))
    except OSError as error:
        diagnostics.append(CommandDiagnostic("", scope, str(directory), "COMMAND_SOURCE_UNAVAILABLE", str(error)))
        return candidates, diagnostics
    if len(paths) > MAX_COMMAND_FILES:
        for path in paths:
            candidates[path.stem.casefold()] = None
            diagnostics.append(CommandDiagnostic(path.stem.casefold(), scope, str(path), "COMMAND_SOURCE_TOO_LARGE",
                                                 f"Command source exceeds {MAX_COMMAND_FILES} files"))
        return candidates, diagnostics
    groups: dict[str, list[Path]] = {}
    for path in paths:
        groups.setdefault(path.stem.casefold(), []).append(path)
    for name, members in groups.items():
        candidates[name] = None
        if len(members) > 1:
            diagnostics.extend(CommandDiagnostic(name, scope, str(path), "COMMAND_NAME_CONFLICT",
                                                 "Command names collide after case normalization") for path in members)
            continue
        path = members[0]
        try:
            candidates[name] = _parse_definition(path, scope)
        except (OSError, ValueError) as error:
            code = error.code if isinstance(error, CommandError) else "COMMAND_FILE_UNAVAILABLE"
            diagnostics.append(CommandDiagnostic(name, scope, str(path), code, str(error)))
    return candidates, diagnostics


def load_command_catalog(
    workspace: str | Path, *, home: str | Path | None = None, skill_names: Iterable[str] = (),
) -> CommandCatalog:
    root = Path(workspace).resolve()
    home = Path(home).resolve() if home is not None else box_agent_home()
    effective: dict[str, CommandDefinition | None] = {}
    diagnostics = []
    for scope, directory in (("user", home / "commands"), ("project", root / ".box-agent" / "commands")):
        candidates, issues = _source(directory, scope)
        effective.update(candidates)
        diagnostics.extend(issues)
    reserved = frozenset(name.removeprefix("/").casefold() for name in COMMANDS)
    skills = frozenset(name.casefold() for name in skill_names)
    for name in sorted(reserved | skills):
        if name in effective:
            definition = effective[name]
            kind = "built-in command or alias" if name in reserved else "explicitly callable Skill"
            previous = next((item for item in reversed(diagnostics) if item.name == name), None)
            scope = definition.source if definition is not None else previous.scope
            path = definition.source_path if definition is not None else previous.path
            revision = definition.revision if definition is not None else previous.revision
            diagnostics.append(CommandDiagnostic(name, scope, path,
                                                 "COMMAND_NAME_CONFLICT", f"Name belongs to an existing {kind}",
                                                 revision))
            effective[name] = None
    return CommandCatalog(
        tuple(definition for name, definition in sorted(effective.items()) if definition is not None),
        tuple(diagnostics), frozenset(name for name, definition in effective.items() if definition is None),
        reserved,
    )


async def aload_command_catalog(
    workspace: str | Path, *, home: str | Path | None = None, skill_names: Iterable[str] = (),
) -> CommandCatalog:
    return await run_session_io(load_command_catalog, workspace, home=home, skill_names=tuple(skill_names))
