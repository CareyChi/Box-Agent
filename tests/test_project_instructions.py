from __future__ import annotations

import asyncio
import ast
import hashlib
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from box_agent.project_context import (
    PROJECT_INSTRUCTIONS_END,
    PROJECT_INSTRUCTIONS_START,
    build_project_startup_context_prompt,
    replace_project_instruction_block,
)
from box_agent.project_instructions import (
    ProjectInstructionError,
    ProjectInstructionRuntime,
    activate_project_instructions,
    bind_project_instructions,
    current_project_instructions,
    project_request_messages,
)
from box_agent.schema import Message


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path.resolve()


def _runtime(tmp_path: Path, **kwargs) -> ProjectInstructionRuntime:
    workspace, home = tmp_path / "project", tmp_path / "user"
    workspace.mkdir()
    home.mkdir()
    return ProjectInstructionRuntime(workspace, home=home, **kwargs)


def _codes(snapshot) -> set[str]:
    return {diagnostic.code for diagnostic in snapshot.diagnostics}


async def test_scope_order_and_access_activation_are_shared_and_immutable(tmp_path):
    home = tmp_path / "user"
    workspace = tmp_path / "ancestor" / "project"
    directory = workspace / "src" / "nested"
    files = [
        _write(home / "AGENTS.md", "user-agents"),
        _write(home / "CLAUDE.md", "user-claude"),
        _write(tmp_path / "AGENTS.md", "far-ancestor"),
        _write(workspace.parent / "AGENTS.md", "near-ancestor"),
        _write(workspace / "AGENTS.md", "workspace-agents"),
        _write(workspace / "CLAUDE.md", "workspace-claude"),
        _write(workspace / "src" / "AGENTS.md", "directory-shallow"),
        _write(directory / "AGENTS.md", "directory-deep"),
        _write(directory / "CLAUDE.md", "directory-claude"),
    ]
    runtime = ProjectInstructionRuntime(workspace, home=home)
    initial = await runtime.snapshot_for_request()
    assert "directory-shallow" not in initial.prompt
    activated = await runtime.activate_authorized_path(directory / "demo.py")
    expected = ["user-agents", "user-claude", "far-ancestor", "near-ancestor",
                "workspace-agents", "workspace-claude", "directory-shallow",
                "directory-deep", "directory-claude"]
    assert [activated.snapshot.prompt.index(text) for text in expected] == sorted(
        activated.snapshot.prompt.index(text) for text in expected
    )
    assert activated.changed and not activated.retry_required
    assert set(files) <= activated.snapshot.pinned_paths
    assert initial.active_directories == ()
    with pytest.raises(FrozenInstanceError):
        initial.revision = "changed"
    with pytest.raises(FrozenInstanceError):
        initial.sources[0].editable = False


async def test_imports_expand_standalone_lines_in_place_and_skip_fences(tmp_path):
    runtime = _runtime(tmp_path)
    root = _write(runtime.workspace / "AGENTS.md", "before\n@rules.md\ninline @ignored.md\n"
                  "```md\n@missing-in-fence.md\n```\n~~~\n@other-missing.md\n~~~\n"
                  '@"rules with spaces.md"\n@"developer\'s guide.md"\nafter\n')
    first = _write(runtime.workspace / "rules.md", "first-import")
    second = _write(runtime.workspace / "rules with spaces.md", "second-import")
    third = _write(runtime.workspace / "developer's guide.md", "third-import")
    snapshot = await runtime.snapshot_for_request()
    assert not snapshot.diagnostics
    assert len(snapshot.imports) == 3
    assert snapshot.prompt.index("before") < snapshot.prompt.index("first-import") < snapshot.prompt.index("second-import")
    assert snapshot.prompt.index("second-import") < snapshot.prompt.index("after")
    assert "@missing-in-fence.md" in snapshot.prompt
    assert "inline @ignored.md" in snapshot.prompt
    assert {root, first, second, third} <= snapshot.pinned_paths


@pytest.mark.parametrize("scope", ["project", "user", "ancestor"])
async def test_import_roots_are_checked_on_every_hop(tmp_path, scope):
    runtime = _runtime(tmp_path)
    outside = _write(tmp_path / "outside" / "secret.md", "outside-content-must-not-load")
    if scope == "user":
        origin = _write(runtime.user_root / "AGENTS.md", "@nested.md")
        nested = _write(runtime.user_root / "nested.md", f"@{outside.as_posix()}")
    elif scope == "ancestor":
        origin = _write(tmp_path / "AGENTS.md", "@outside/secret.md")
        nested = origin
    else:
        origin = _write(runtime.workspace / "AGENTS.md", "@nested.md")
        nested = _write(runtime.workspace / "nested.md", f"@{outside.as_posix()}")
    snapshot = await runtime.refresh()
    assert "PROJECT_INSTRUCTION_OUTSIDE_ROOT" in _codes(snapshot)
    assert snapshot.prompt == ""
    assert not any(source.content == "outside-content-must-not-load" for source in snapshot.sources)
    assert outside not in snapshot.pinned_paths
    assert origin in snapshot.pinned_paths and nested in snapshot.pinned_paths
    with pytest.raises(ProjectInstructionError):
        await runtime.snapshot_for_request()


async def test_explicit_extra_root_allows_import_and_access_but_not_arbitrary_full_path(tmp_path):
    extra = tmp_path / "extra"
    runtime = _runtime(tmp_path, extra_allowed_directories=(extra,))
    _write(extra / "imported.md", "allowed-import")
    _write(runtime.workspace / "AGENTS.md", f'@"{(extra / "imported.md").as_posix()}"')
    _write(extra / "AGENTS.md", "extra-directory-rule")
    outside = _write(tmp_path / "external" / "AGENTS.md", "unapproved-external-rule")
    initial = await runtime.snapshot_for_request()
    assert "allowed-import" in initial.prompt and "extra-directory-rule" not in initial.prompt
    arbitrary = await runtime.activate_authorized_path(outside.parent / "file.py", for_write=True)
    assert not arbitrary.changed and not arbitrary.retry_required
    assert outside not in arbitrary.snapshot.pinned_paths
    activation = await runtime.activate_authorized_path(extra, is_directory=True)
    assert "extra-directory-rule" in activation.snapshot.prompt
    assert extra.resolve() in activation.snapshot.active_directories
    removed = await runtime.set_extra_allowed_directories(())
    assert extra.resolve() not in removed.active_directories
    assert "PROJECT_INSTRUCTION_OUTSIDE_ROOT" in _codes(removed)


async def test_adding_an_explicit_root_does_not_activate_its_directory_rules(tmp_path):
    runtime = _runtime(tmp_path)
    extra = _write(tmp_path / "extra" / "AGENTS.md", "load-only-after-access").parent
    snapshot = await runtime.set_extra_allowed_directories((extra,))
    assert "load-only-after-access" not in snapshot.prompt
    active = await runtime.activate_authorized_path(extra / "demo.txt")
    assert "load-only-after-access" in active.snapshot.prompt


async def test_hash_refresh_observes_edits_without_rewriting_prior_snapshot(tmp_path):
    runtime = _runtime(tmp_path)
    path = _write(runtime.workspace / "AGENTS.md", "original rule")
    original = await runtime.snapshot_for_request()
    assert (await runtime.refresh()).revision == original.revision
    path.write_text("replacement rule", encoding="utf-8")
    refreshed = await runtime.refresh()
    assert refreshed.revision != original.revision
    assert "original rule" in original.prompt and "replacement rule" not in original.prompt
    assert "replacement rule" in refreshed.prompt and "original rule" not in refreshed.prompt
    source = next(source for source in refreshed.sources if source.path == path)
    assert source.revision == hashlib.sha256(path.read_bytes()).hexdigest()
    path.unlink()
    removed = await runtime.refresh()
    assert not removed.diagnostics
    assert path not in removed.pinned_paths


@pytest.mark.parametrize("source_content", [None, "", " \n\t\n", "@empty.md"])
async def test_no_instruction_body_has_zero_request_overhead(tmp_path, source_content):
    runtime = _runtime(tmp_path)
    if source_content is not None:
        _write(runtime.workspace / "AGENTS.md", source_content)
        _write(runtime.workspace / "empty.md", "")
    snapshot = await runtime.snapshot_for_request()
    assert snapshot.prompt == "" and not snapshot.diagnostics
    system = Message(role="system", content="fixed original system text")
    system.__dict__["_surface_seq"] = 12
    user = Message(role="user", content="original user text")
    projected = await project_request_messages([system, user], runtime=runtime)
    assert projected == [system, user]
    assert projected[0] is system and projected[1] is user
    assert (await project_request_messages([user], runtime=runtime)) == [user]


async def test_cleared_instruction_sources_remove_all_managed_blocks_only(tmp_path):
    runtime = _runtime(tmp_path)
    source = _write(runtime.workspace / "AGENTS.md", "rule removed later")
    snapshot = await runtime.snapshot_for_request()
    block = replace_project_instruction_block("", snapshot.prompt)
    first = Message(role="system", content="fixed prefix\n" + block + "\nfixed suffix")
    second = Message(role="system", content=[{"type": "text", "text": "fixed second block"},
                                             {"type": "text", "text": block},
                                             {"type": "text", "text": "fixed third block"}])
    user = Message(role="user", content="accepted original")
    source.unlink()
    projected = await project_request_messages([first, second, user], runtime=runtime)
    assert runtime.snapshot.prompt == ""
    assert projected[0].content == "fixed prefix\n\nfixed suffix"
    assert projected[1].content == [{"type": "text", "text": "fixed second block"},
                                   {"type": "text", "text": "fixed third block"}]
    assert projected[2] is user
    assert "rule removed later" in first.content
    assert second.content[1]["text"] == block


async def test_cleared_instruction_only_system_message_is_removed(tmp_path):
    runtime = _runtime(tmp_path)
    source = _write(runtime.workspace / "AGENTS.md", "temporary instruction")
    user = Message(role="user", content="original accepted input")
    initial = await project_request_messages([user], runtime=runtime)
    assert len(initial) == 2 and initial[0].role == "system"
    source.unlink()
    projected = await project_request_messages(initial, runtime=runtime)
    assert projected == [user] and projected[0] is user


async def test_parallel_tool_read_cannot_let_write_skip_undelivered_rules(tmp_path):
    runtime = _runtime(tmp_path)
    target = runtime.workspace / "src" / "demo.py"
    _write(target.parent / "AGENTS.md", "new local write rule")
    await runtime.snapshot_for_request()
    read = await runtime.activate_authorized_path(target)
    assert read.changed
    first = await runtime.activate_authorized_path(target, for_write=True)
    second = await runtime.activate_authorized_path(target, for_write=True)
    assert first.retry_required and second.retry_required
    assert not target.exists()
    await runtime.snapshot_for_request()
    assert not (await runtime.activate_authorized_path(target, for_write=True)).retry_required


async def test_first_write_discovery_retries_but_empty_directory_activation_does_not(tmp_path):
    runtime = _runtime(tmp_path)
    await runtime.snapshot_for_request()
    empty = runtime.workspace / "empty" / "new.py"
    activation = await runtime.activate_authorized_path(empty, for_write=True)
    assert activation.changed and not activation.retry_required
    _write(empty.parent / "AGENTS.md", "newly-created-rule")
    activation = await runtime.activate_authorized_path(empty, for_write=True)
    assert activation.retry_required and "newly-created-rule" in activation.snapshot.prompt


async def test_missing_import_and_cycle_report_repairable_parent_revision(tmp_path):
    runtime = _runtime(tmp_path)
    parent = _write(runtime.workspace / "AGENTS.md", "@missing.md\n@cycle.md")
    _write(runtime.workspace / "cycle.md", "@AGENTS.md")
    snapshot = await runtime.refresh()
    assert {"PROJECT_INSTRUCTION_MISSING", "PROJECT_INSTRUCTION_CYCLE"} <= _codes(snapshot)
    assert all(diagnostic.revision for diagnostic in snapshot.diagnostics)
    assert all(diagnostic.line for diagnostic in snapshot.diagnostics)
    assert any(source.path == parent and source.editable for source in snapshot.sources)
    assert snapshot.prompt == ""


@pytest.mark.parametrize("count, valid", [(8, True), (9, False)])
async def test_import_depth_bound(tmp_path, count, valid):
    runtime = _runtime(tmp_path)
    _write(runtime.workspace / "AGENTS.md", "@rule-1.md")
    for index in range(1, count + 1):
        _write(runtime.workspace / f"rule-{index}.md", f"@rule-{index + 1}.md" if index < count else "leaf")
    snapshot = await runtime.refresh()
    assert ("PROJECT_INSTRUCTION_DEPTH_LIMIT" not in _codes(snapshot)) is valid
    assert bool(snapshot.prompt) is valid


@pytest.mark.parametrize("count, valid", [(64, True), (65, False)])
async def test_unique_file_count_bound(tmp_path, count, valid):
    runtime = _runtime(tmp_path)
    _write(runtime.workspace / "AGENTS.md", "\n".join(f"@rule-{index}.md" for index in range(count - 1)))
    for index in range(count - 1):
        _write(runtime.workspace / f"rule-{index}.md", f"rule {index}")
    snapshot = await runtime.refresh()
    assert ("PROJECT_INSTRUCTION_FILE_LIMIT" not in _codes(snapshot)) is valid
    assert bool(snapshot.prompt) is valid


@pytest.mark.parametrize("size, valid", [(64 * 1024, True), (64 * 1024 + 1, False)])
async def test_single_file_size_limit_is_explicit_and_not_truncated(tmp_path, size, valid):
    runtime = _runtime(tmp_path)
    path = _write(runtime.workspace / "AGENTS.md", "x" * size)
    snapshot = await runtime.refresh()
    source = next(source for source in snapshot.sources if source.path == path)
    assert ("PROJECT_INSTRUCTION_SIZE_LIMIT" not in _codes(snapshot)) is valid
    if valid:
        assert source.content == "x" * size and source.revision and source.editable
    else:
        assert source.content is None and source.revision is None and not source.editable
        read = await runtime.read_source(source.id)
        assert read["content"] is None and "65536 bytes" in read["diagnostics"][0]["message"]
        with pytest.raises(ProjectInstructionError, match="read-only"):
            await runtime.write_source(source.id, "smaller", expected_revision=None)


async def test_total_byte_limit_includes_imported_sources(tmp_path):
    runtime = _runtime(tmp_path)
    _write(runtime.workspace / "AGENTS.md", "\n".join(f"@rule-{index}.md" for index in range(8)))
    for index in range(8):
        _write(runtime.workspace / f"rule-{index}.md", "x" * (64 * 1024))
    snapshot = await runtime.refresh()
    assert "PROJECT_INSTRUCTION_TOTAL_LIMIT" in _codes(snapshot)
    assert snapshot.prompt == ""


async def test_missing_import_candidates_cannot_expand_unbounded_graph(tmp_path):
    runtime = _runtime(tmp_path)
    _write(runtime.workspace / "AGENTS.md", "\n".join(f"@missing-{index}.md" for index in range(1000)))
    snapshot = await runtime.refresh()
    assert "PROJECT_INSTRUCTION_FILE_LIMIT" in _codes(snapshot)
    assert len(snapshot.imports) == 64
    assert len(snapshot.sources) < 70
    assert snapshot.prompt == ""


async def test_symlink_alias_dedup_cycle_and_escape(tmp_path):
    runtime = _runtime(tmp_path)
    real = _write(runtime.workspace / "rules.md", "unique-import-content")
    alias = runtime.workspace / "alias.md"
    try:
        alias.symlink_to(real)
    except OSError as error:
        pytest.skip(f"OS does not permit symlinks: {error}")
    _write(runtime.workspace / "AGENTS.md", "@rules.md\n@alias.md")
    snapshot = await runtime.snapshot_for_request()
    assert snapshot.prompt.count("unique-import-content") == 1
    real.write_text("@alias.md", encoding="utf-8")
    assert "PROJECT_INSTRUCTION_CYCLE" in _codes(await runtime.refresh())
    real.write_text("unique-import-content", encoding="utf-8")
    alias.unlink()
    outside = _write(tmp_path / "external.md", "external-not-readable")
    alias.symlink_to(outside)
    denied = await runtime.refresh()
    assert "PROJECT_INSTRUCTION_OUTSIDE_ROOT" in _codes(denied)
    assert not any(source.content == "external-not-readable" for source in denied.sources)


async def test_request_projection_preserves_history_metadata_and_dynamic_single_block(tmp_path):
    runtime = _runtime(tmp_path)
    path = _write(runtime.workspace / "AGENTS.md", "first-rule")
    system = Message(role="system", content="fixed prefix\n" + build_project_startup_context_prompt(runtime.workspace))
    system.__dict__["_surface_seq"] = 37
    system._tool_result_submitted = True
    user = Message(role="user", content="accepted user input", input_facts={"original": "kept"})
    first = await project_request_messages([system, user], runtime=runtime)
    assert first[0] is not system and first[1] is user
    assert first[0]._surface_seq == 37 and first[0]._tool_result_submitted
    assert "first-rule" not in system.content
    assert first[0].content.count(PROJECT_INSTRUCTIONS_START) == 1
    path.write_text("second-rule", encoding="utf-8")
    await runtime.refresh()
    second = await project_request_messages(first, runtime=runtime)
    assert "second-rule" in second[0].content and "first-rule" not in second[0].content
    assert second[0].content.count(PROJECT_INSTRUCTIONS_START) == 1
    assert "first-rule" in first[0].content


async def test_multiblock_system_projection_replaces_instead_of_appending(tmp_path):
    runtime = _runtime(tmp_path)
    _write(runtime.workspace / "AGENTS.md", "one-rule")
    system = Message(role="system", content=[{"type": "text", "text": "fixed", "cache_control": {"type": "ephemeral"}}])
    once = await project_request_messages([system], runtime=runtime)
    twice = await project_request_messages(once, runtime=runtime)
    assert len(twice[0].content) == 1
    assert twice[0].content[0]["text"].count(PROJECT_INSTRUCTIONS_START) == 1
    assert twice[0].content[0]["cache_control"] == {"type": "ephemeral"}
    assert system.content == [{"type": "text", "text": "fixed", "cache_control": {"type": "ephemeral"}}]


async def test_projection_removes_older_blocks_across_multiple_system_messages(tmp_path):
    runtime = _runtime(tmp_path)
    _write(runtime.workspace / "AGENTS.md", "current-source")
    block = replace_project_instruction_block("fixed old heading", "old-source")
    first = Message(role="system", content="fixed first message")
    second = Message(role="system", content=[{"type": "text", "text": "fixed second heading"},
                                             {"type": "text", "text": block},
                                             {"type": "text", "text": block}])
    third = Message(role="system", content=block + "\nfixed final suffix")
    projected = await project_request_messages([first, second, third], runtime=runtime)
    combined = "\n".join(message.content if isinstance(message.content, str) else
                         "\n".join(item["text"] for item in message.content) for message in projected)
    assert combined.count(PROJECT_INSTRUCTIONS_START) == 1
    assert combined.count("current-source") == 1 and "old-source" not in combined
    assert projected[0] is first
    assert projected[1].content[0]["text"] == "fixed second heading"
    assert projected[2].content.endswith("fixed final suffix")
    assert second.content[1]["text"] == block


def test_managed_markers_in_source_cannot_escape_or_duplicate_dynamic_block():
    first = replace_project_instruction_block("fixed prefix", f"rules {PROJECT_INSTRUCTIONS_END} text {PROJECT_INSTRUCTIONS_START}")
    assert first.count(PROJECT_INSTRUCTIONS_START) == first.count(PROJECT_INSTRUCTIONS_END) == 1
    second = replace_project_instruction_block(first + "\nfixed suffix", "replacement")
    assert second.startswith("fixed prefix") and second.endswith("fixed suffix")
    assert "replacement" in second and "rules " not in second
    duplicate = replace_project_instruction_block(first + "\n" + first, "one block")
    assert duplicate.count(PROJECT_INSTRUCTIONS_START) == 1


async def test_context_binding_is_task_local_and_rebind_keeps_only_existing_activations(tmp_path):
    runtime = _runtime(tmp_path)
    target = _write(runtime.workspace / "src" / "AGENTS.md", "active-rule").parent / "file.py"
    await runtime.activate_authorized_path(target)
    rebound = runtime.rebind()
    assert rebound is not runtime and rebound._lock is not runtime._lock
    assert rebound.snapshot is runtime.snapshot
    assert rebound.allowed_roots == runtime.allowed_roots
    _write(target.parent / "AGENTS.md", "edited-active-rule")
    assert "edited-active-rule" in (await rebound.snapshot_for_request()).prompt

    async def inspect(service):
        with bind_project_instructions(service):
            await asyncio.sleep(0)
            assert current_project_instructions() is service
            activation = await activate_project_instructions(target)
            return activation.snapshot.revision

    revisions = await asyncio.gather(inspect(runtime), inspect(rebound))
    assert revisions[0] == revisions[1]
    assert current_project_instructions() is None
    assert await activate_project_instructions(target) is None
    message = Message(role="user", content="original")
    assert (await project_request_messages([message]))[0] is message


def test_instruction_service_does_not_import_host_adapters():
    import box_agent.project_instructions as instructions

    tree = ast.parse(Path(instructions.__file__).read_text(encoding="utf-8"))
    imports = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    imports += [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    assert not any(name.startswith(("box_agent.cli", "box_agent.acp", "cli", "acp")) for name in imports)


@pytest.mark.parametrize("scope", ["workspace", "external", "enclosing"])
@pytest.mark.parametrize("reverse_roots", [False, True])
async def test_overlapping_roots_keep_every_authorized_ancestor(tmp_path, scope, reverse_roots):
    workspace = tmp_path / "project"
    if scope == "external":
        root = tmp_path / "external-parent" / "approved"
    elif scope == "enclosing":
        root = tmp_path / "approved"
        workspace = root / "project"
    else:
        root = workspace
    workspace.mkdir(parents=True)
    middle = (workspace if scope == "enclosing" else root) / "middle"
    deep = middle / "deep"
    _write(root / "AGENTS.md", "authorized-root-rule")
    _write(middle / "AGENTS.md", "authorized-middle-rule")
    _write(deep / "AGENTS.md", "authorized-deep-rule")
    if scope == "external":
        _write(root.parent / "AGENTS.md", "unapproved-parent-rule")
    roots = [root, deep]
    if reverse_roots:
        roots.reverse()
    runtime = ProjectInstructionRuntime(workspace, home=tmp_path / "user",
                                        extra_allowed_directories=roots)
    await runtime.snapshot_for_request()
    activation = await runtime.activate_authorized_path(deep / "data.txt")
    prompt = activation.snapshot.prompt
    names = ["authorized-root-rule", "authorized-middle-rule", "authorized-deep-rule"]
    assert [prompt.index(name) for name in names] == sorted(prompt.index(name) for name in names)
    assert all(prompt.count(name) == 1 for name in names)
    assert "unapproved-parent-rule" not in prompt
    assert {root.resolve(), middle.resolve(), deep.resolve()} <= set(activation.snapshot.active_directories)


@pytest.mark.parametrize("rebound", [False, True])
async def test_directory_limit_preserves_accepted_snapshot_and_pending_state(tmp_path, monkeypatch, rebound):
    import box_agent.project_instructions as instructions

    assert instructions.MAX_ACTIVE_DIRECTORIES == 1024
    monkeypatch.setattr(instructions, "MAX_ACTIVE_DIRECTORIES", 3)
    runtime = _runtime(tmp_path)
    _write(runtime.workspace / "AGENTS.md", "root-policy")
    first = _write(runtime.workspace / "one" / "AGENTS.md", "accepted-policy").parent
    second = runtime.workspace / "two"
    await runtime.activate_authorized_path(first / "data.txt")
    await runtime.activate_authorized_path(second / "data.txt")
    if rebound:
        runtime = runtime.rebind()
    before = runtime.snapshot
    active = set(runtime._active_directories)
    roots, dirty = runtime.allowed_roots, runtime._dirty
    target = runtime.workspace / "three" / "data.txt"
    with pytest.raises(ProjectInstructionError) as failed:
        await runtime.activate_authorized_path(target, for_write=True)
    assert failed.value.code == "PROJECT_INSTRUCTION_DIRECTORY_LIMIT"
    assert failed.value.diagnostics[0].to_dict()["path"] == str(target.resolve())
    assert "4 directories" in str(failed.value) and "limit is 3" in str(failed.value)
    assert runtime.snapshot is before
    assert runtime._active_directories == active
    assert runtime.allowed_roots == roots and runtime._dirty is dirty
    assert "accepted-policy" in before.prompt
    same = await runtime.activate_authorized_path(first / ".." / "one" / "data.txt")
    assert set(same.snapshot.active_directories) == active
    assert not same.retry_required
    assert set(runtime.rebind().snapshot.active_directories) == active


@pytest.mark.parametrize("stage", ["construct", "expanduser", "resolve"])
async def test_import_path_failures_leave_parent_diagnostics_and_repair_access(tmp_path, monkeypatch, stage):
    import box_agent.project_instructions as instructions

    runtime = _runtime(tmp_path)
    target_text = "broken-import.md"
    source_path = (runtime.workspace / "AGENTS.md").resolve()
    source_path.write_bytes(f"partial rule\n@{target_text}\n".encode("utf-8"))
    original_path = Path
    if stage == "construct":
        def construct(value, *args, **kwargs):
            if value == target_text:
                raise ValueError("invalid import path")
            return original_path(value, *args, **kwargs)
        monkeypatch.setattr(instructions, "Path", construct)
    elif stage == "expanduser":
        original_expand = Path.expanduser

        def expand(path):
            if str(path) == target_text:
                raise RuntimeError("unknown user in instruction import")
            return original_expand(path)
        monkeypatch.setattr(Path, "expanduser", expand)
    else:
        original_resolve = Path.resolve

        def resolve(path, *args, **kwargs):
            if path.name == target_text:
                raise OSError("instruction import cannot be resolved")
            return original_resolve(path, *args, **kwargs)
        monkeypatch.setattr(Path, "resolve", resolve)

    snapshot = await runtime.refresh()
    assert snapshot.prompt == ""
    (diagnostic,) = snapshot.diagnostics
    parent = next(source for source in snapshot.sources if source.path == source_path)
    assert diagnostic.to_dict() == {
        "code": "PROJECT_INSTRUCTION_PATH_ERROR",
        "message": diagnostic.message,
        "sourceId": parent.id,
        "path": str(source_path),
        "revision": hashlib.sha256(source_path.read_bytes()).hexdigest(),
        "line": 2,
        "target": target_text,
    }
    listing = await runtime.list_sources()
    assert listing["diagnostics"][0]["sourceId"] == parent.id
    read = await runtime.read_source(parent.id)
    assert read["editable"] and read["content"] == f"partial rule\n@{target_text}\n"
    assert read["diagnostics"][0]["line"] == 2
    with pytest.raises(ProjectInstructionError) as blocked:
        await project_request_messages([Message(role="system", content="fixed")], runtime=runtime)
    assert blocked.value.code == diagnostic.code
    await runtime.write_source(parent.id, "repaired policy", expected_revision=parent.revision)
    repaired = await runtime.snapshot_for_request()
    assert not repaired.diagnostics and "repaired policy" in repaired.prompt
