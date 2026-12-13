from hashlib import sha256
import json

import pytest

from box_agent.api.input import UserInput
from box_agent.custom_commands import (
    MAX_COMMAND_BYTES, MAX_COMMAND_FILES, MAX_COMMAND_EXPANSION_BYTES, CommandError, CommandInvocation,
    aload_command_catalog, load_command_catalog,
)


def command_file(tmp_path, name="demo", text="Task: $ARGUMENTS", *, scope="user"):
    directory = (tmp_path / "home" / "commands" if scope == "user" else
                 tmp_path / "work" / ".box-agent" / "commands")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}.md"
    path.write_text(text, encoding="utf-8", newline="")
    return path


def catalog(tmp_path, **kwargs):
    return load_command_catalog(tmp_path / "work", home=tmp_path / "home", **kwargs)


def test_project_override_and_top_level_listing_keep_exact_revision(tmp_path):
    command_file(tmp_path, text="User")
    path = command_file(tmp_path, "DeMo", "---\nname: DEMO\ndescription: 项目命令\nargument-hint: '<path>'\n---\nProject", scope="project")
    nested = path.parent / "nested"
    nested.mkdir()
    (nested / "ignored.md").write_text("not top level", encoding="utf-8")
    loaded = catalog(tmp_path)
    assert len(loaded.definitions) == 1
    definition, = loaded.definitions
    assert definition.name == "demo"
    assert definition.source == "project"
    assert definition.revision == sha256(path.read_bytes()).hexdigest()
    assert loaded.list() == {"commands": [{
        "name": "demo", "description": "项目命令", "argumentHint": "<path>",
        "source": {"scope": "project", "path": str(path)},
        "revision": definition.revision, "diagnostics": [],
    }], "diagnostics": []}
    assert loaded.resolve("/DEMO").expanded_text == "Project"


@pytest.mark.parametrize("frontmatter", [
    "name: wrong", "name: null", "name: ' bad '", "name: ''", "name: 3",
    "description: true", "argument-hint: [x]", "model: null", "model: []", "model: ' '",
    "allowed-tools: null", "allowed-tools: true", "allowed-tools: [Read, 3]",
    "allowed-tools: ['']", "allowed-tools: ['   ']", "allowed-tools: 'Grep(bad)'",
    "allowed-tools: 'Bash(unclosed'", "allowed-tools: 'Bash(a)Read'",
    "unknown-field: ignored", "description: first\ndescription: second",
    "[name, demo]", "null", "true: value", "!!python/object:demo {}",
    pytest.param("description: " + "[" * 600 + "x" + "]" * 600, id="deep-yaml"),
])
def test_invalid_project_definition_blocks_fallback_without_hiding_other_commands(tmp_path, frontmatter):
    command_file(tmp_path, text="user fallback must not run")
    command_file(tmp_path, text=f"---\n{frontmatter}\n---\nbody", scope="project")
    command_file(tmp_path, "valid", "valid body")
    loaded = catalog(tmp_path)
    assert [item.name for item in loaded.definitions] == ["valid"]
    assert any(item.code == "COMMAND_FRONTMATTER_INVALID" and item.scope == "project" for item in loaded.diagnostics)
    with pytest.raises(CommandError) as caught:
        loaded.resolve("/demo anything")
    assert caught.value.code == "COMMAND_DEFINITION_INVALID"
    assert caught.value.diagnostics[0]["source"]["scope"] == "project"
    assert loaded.resolve("/valid").expanded_text == "valid body"


def test_empty_frontmatter_bom_and_unterminated_frontmatter(tmp_path):
    path = command_file(tmp_path, text="\ufeff---\n# no fields\n---\n正文\r\n")
    loaded = catalog(tmp_path)
    assert loaded.resolve("/demo").expanded_text == "正文\r\n"
    assert loaded.definitions[0].revision == sha256(path.read_bytes()).hexdigest()
    path.write_text("---\ndescription: missing closing delimiter", encoding="utf-8")
    assert catalog(tmp_path).diagnostics[0].code == "COMMAND_FRONTMATTER_INVALID"


@pytest.mark.parametrize(("allowed", "expected"), [
    (None, None), ("[]", ()), ("''", ()),
    ("'Read(src/**), Bash(git log:*)'", ("Read(src/**)", "Bash(git log:*)")),
    ("['Read', 'Edit(a,b.txt) Bash(echo (ok))']", ("Read", "Edit(a,b.txt)", "Bash(echo (ok))")),
])
def test_allowed_tools_preserve_inherit_empty_and_shared_rule_syntax(tmp_path, allowed, expected):
    fields = "description: rules" + (f"\nallowed-tools: {allowed}" if allowed is not None else "")
    command_file(tmp_path, text=f"---\n{fields}\n---\nbody")
    invocation = catalog(tmp_path).resolve("/demo")
    assert invocation.allowed_tools == expected
    assert invocation.snapshot()["allowedTools"] == (None if expected is None else list(expected))
    assert CommandInvocation.from_snapshot(invocation.snapshot()).allowed_tools == expected


@pytest.mark.parametrize("name", ["help", "todos", "info", "adddir", "q"])
def test_builtin_names_and_aliases_remain_reserved(tmp_path, name):
    command_file(tmp_path, name.upper(), "conflicting custom body")
    loaded = catalog(tmp_path)
    assert loaded.definitions == ()
    assert loaded.diagnostics[0].code == "COMMAND_NAME_CONFLICT"
    assert loaded.resolve(f"/{name}") is None


def test_skill_conflict_is_explicit_and_keeps_skills_management_unclaimed(tmp_path):
    command_file(tmp_path, "sheet", "conflicting body")
    loaded = catalog(tmp_path, skill_names=["SHEET"])
    assert loaded.definitions == ()
    with pytest.raises(CommandError) as caught:
        loaded.resolve("/sheet work")
    assert caught.value.code == "COMMAND_NAME_CONFLICT"
    assert loaded.resolve("/skills use sheet") is None


def test_casefold_duplicate_is_rejected_where_filesystem_allows_both_names(tmp_path):
    first = command_file(tmp_path, "DeMo", "first")
    second = command_file(tmp_path, "demo", "second")
    loaded = catalog(tmp_path)
    if first.samefile(second):
        # A case-insensitive filesystem replaces the same file; no duplicate exists.
        assert len(loaded.definitions) == 1
        assert loaded.resolve("/DEMO").expanded_text == "second"
    else:
        assert loaded.definitions == ()
        assert len(loaded.diagnostics) == 2
        with pytest.raises(CommandError, match="COMMAND_NAME_CONFLICT"):
            loaded.resolve("/demo")


@pytest.mark.parametrize(("raw", "tail"), [
    ("/demo", ""), ("/demo x", "x"), ("/demo  A  ", " A  "),
    ("/demo\nA\n", "A\n"), ("/demo\r\nA\r\n", "A\r\n"),
    (" \t /DeMo\t\t中文 'quoted value' \n", "\t中文 'quoted value' \n"),
    ("/demo   ", "  "), ("/demo $ARGUMENTS `echo private` ${HOME}", "$ARGUMENTS `echo private` ${HOME}"),
])
def test_argument_span_is_literal_and_never_recursively_expanded(tmp_path, raw, tail):
    command_file(tmp_path, text="first[$ARGUMENTS] last[$ARGUMENTS]")
    invocation = catalog(tmp_path).resolve(raw)
    assert invocation.expanded_text == f"first[{tail}] last[{tail}]"
    assert invocation.original_input.user_text == raw
    assert invocation.original_fingerprint == UserInput.text(raw).fingerprint()


def test_arguments_append_when_no_placeholder_and_whitespace_is_not_dropped(tmp_path):
    command_file(tmp_path, text="body\n")
    loaded = catalog(tmp_path)
    assert loaded.resolve("/demo").expanded_text == "body\n"
    assert loaded.resolve("/demo  ").expanded_text == "body\n\n\nArguments:\n "


@pytest.mark.parametrize("text", ["ordinary /demo", "`/demo`", "/demo/sub", "/demo!", "/demolition", "/unknown"])
def test_only_an_entire_leading_command_token_is_resolved(tmp_path, text):
    command_file(tmp_path)
    assert catalog(tmp_path).resolve(text) is None


def test_ordered_blocks_and_frozen_copies_survive_file_and_request_changes(tmp_path):
    path = command_file(tmp_path, text="expanded: $ARGUMENTS")
    value = UserInput((
        {"type": "text", "text": "/demo first  "},
        {"type": "image", "mimeType": "image/png", "data": "fixture-image-bytes"},
        {"type": "text", "text": "/demo remains literal\n"},
        {"type": "resource_link", "uri": "file:///fixture/resource.bin", "name": "resource.bin"},
    ), input_id="fixture-command-turn")
    invocation = catalog(tmp_path).resolve(value)
    original = value.to_dict()
    assert invocation.expanded_input.blocks[0]["text"] == "expanded: first  "
    assert invocation.expanded_input.blocks[1:] == value.blocks[1:]
    assert invocation.expanded_input.input_id == value.input_id
    assert invocation.original_fingerprint == value.fingerprint()
    path.unlink()
    value.blocks[0]["text"] = "changed outside invocation"
    snapshot = json.loads(json.dumps(invocation.snapshot()))
    restored = CommandInvocation.from_snapshot(snapshot)
    assert restored.original_input.to_dict() == original
    assert restored.expanded_text == "expanded: first  \n/demo remains literal\n"
    snapshot["expandedInput"]["blocks"][0]["text"] = "changed snapshot copy"
    restored.expanded_input.blocks[0]["text"] = "changed returned copy"
    assert restored.expanded_input.blocks[0]["text"] == "expanded: first  "
    assert catalog(tmp_path).resolve("/demo first  ") is None
    image_first = UserInput((original["blocks"][1], original["blocks"][0]))
    assert catalog(tmp_path).resolve(image_first) is None


@pytest.mark.parametrize("edit", [
    lambda value: value.update(schemaVersion=True),
    lambda value: value.update(extra=True),
    lambda value: value.update(originalFingerprint="changed"),
    lambda value: value.update(name="other"),
    lambda value: value.update(allowedTools=[""]),
    lambda value: value["expandedInput"].update(input_id="another-turn"),
    lambda value: value["expandedInput"]["blocks"].append({"type": "text", "text": "added"}),
])
def test_corrupt_frozen_invocations_are_rejected(tmp_path, edit):
    command_file(tmp_path)
    snapshot = catalog(tmp_path).resolve("/demo x").snapshot()
    edit(snapshot)
    with pytest.raises(ValueError):
        CommandInvocation.from_snapshot(snapshot)


@pytest.mark.parametrize("fields", ["model: configured", "allowed-tools: []", "allowed-tools: ''", "allowed-tools: Read"])
def test_active_injection_with_explicit_local_options_requires_new_turn(tmp_path, fields):
    command_file(tmp_path, text=f"---\n{fields}\n---\nbody")
    loaded = catalog(tmp_path)
    assert loaded.resolve("/demo").requires_new_turn
    with pytest.raises(CommandError) as caught:
        loaded.resolve("/demo", active=True)
    assert caught.value.code == "COMMAND_REQUIRES_NEW_TURN"


def test_plain_expansion_can_be_an_active_supplement(tmp_path):
    command_file(tmp_path)
    result = catalog(tmp_path).resolve("/demo next", active=True)
    assert not result.requires_new_turn
    assert result.expanded_text == "Task: next"


def test_byte_and_file_limits_report_without_silent_truncation(tmp_path):
    path = command_file(tmp_path, text="x" * MAX_COMMAND_BYTES)
    assert len(catalog(tmp_path).resolve("/demo").expanded_text) == MAX_COMMAND_BYTES
    path.write_bytes(b"x" * (MAX_COMMAND_BYTES + 1))
    assert catalog(tmp_path).diagnostics[0].code == "COMMAND_FILE_TOO_LARGE"
    path.write_bytes(b"\xff")
    assert catalog(tmp_path).diagnostics[0].code == "COMMAND_FRONTMATTER_INVALID"
    path.unlink()
    for index in range(MAX_COMMAND_FILES + 1):
        command_file(tmp_path, f"cmd{index}", "body")
    command_file(tmp_path, "independent", "project survives", scope="project")
    loaded = catalog(tmp_path)
    assert [item.name for item in loaded.definitions] == ["independent"]
    assert {item.code for item in loaded.diagnostics} == {"COMMAND_SOURCE_TOO_LARGE"}
    with pytest.raises(CommandError):
        loaded.resolve("/cmd256")


def test_expansion_limit_counts_utf8_and_placeholder_multiplication_before_replacement(tmp_path):
    command_file(tmp_path, text="$ARGUMENTS" * 1024)
    loaded = catalog(tmp_path)
    assert len(loaded.resolve("/demo " + "a" * 1024).expanded_text.encode("utf-8")) == MAX_COMMAND_EXPANSION_BYTES
    with pytest.raises(CommandError, match="COMMAND_EXPANSION_TOO_LARGE"):
        loaded.resolve("/demo " + "a" * 1025)
    with pytest.raises(CommandError, match="COMMAND_EXPANSION_TOO_LARGE"):
        loaded.resolve("/demo " + "中" * 342)


@pytest.mark.parametrize("name", ["bad name", ".hidden", "bad(parentheses)"])
def test_invalid_filenames_are_diagnosed_without_becoming_commands(tmp_path, name):
    command_file(tmp_path, name)
    loaded = catalog(tmp_path)
    assert loaded.definitions == ()
    assert loaded.diagnostics[0].code == "COMMAND_NAME_INVALID"


@pytest.mark.asyncio
async def test_async_catalog_uses_configured_home_without_creating_files(tmp_path, monkeypatch):
    command_file(tmp_path)
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "home"))
    loaded = await aload_command_catalog(tmp_path / "work")
    assert loaded.resolve("/demo async").expanded_text == "Task: async"
    assert not (tmp_path / "work").exists()
