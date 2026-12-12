"""A promotion approves a memory snapshot, including across host wait windows."""

from __future__ import annotations

import asyncio
import sys
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from box_agent.acp import _MemoryProposalNegotiator
from box_agent.cli_memory_proposal import CLIMemoryProposalNegotiator
from box_agent.events import MemoryPromotionCandidate, MemoryProposalEvent
from box_agent.memory import MemoryManager, MemoryPromotionConflictError, MemoryTransactionBusyError
from box_agent.tools.memory_tool import MemoryWriteTool
from tests.test_acp_memory_proposal import _make_agent
from tests.test_memory import _make_planner_llm


async def _planned_memory(tmp_path: Path):
    manager = MemoryManager(memory_dir=str(tmp_path / "memory"))
    manager.write_core("- Existing preference")
    manager.write_context("- Candidate preference", topic="preferences")
    candidate = manager.read_all_context_entries()[0]
    plan = await manager.plan_promotion([candidate], _make_planner_llm({
        "new_core": "- Existing preference\n- Candidate preference",
        "consumed_entry_ids": [candidate.id],
        "rationale": "Keep the stable preference",
    }))
    assert plan is not None
    return manager, candidate, plan


def _memory_files(manager: MemoryManager) -> dict[str, bytes]:
    return {
        path.relative_to(manager.memory_dir).as_posix(): path.read_bytes()
        for path in manager.memory_dir.rglob("*")
        if path.is_file() and path.name != ".memory.lock"
    }


@pytest.mark.parametrize("change", ["core", "candidate", "deleted"])
async def test_approval_preserves_updates_saved_after_plan(tmp_path: Path, change):
    manager, candidate, plan = await _planned_memory(tmp_path)
    if change == "core":
        result = await MemoryWriteTool(manager).execute(
            "- New permanent fact added after plan", category="core", mode="append",
        )
        assert result.success and "New permanent fact" in result.content
    elif change == "candidate":
        assert manager.apply_context_operations([{
            "action": "replace", "old": candidate.content,
            "new": "- Candidate preference corrected after plan",
        }])
        assert manager.read_all_context_entries()[0].id == candidate.id
    else:
        manager.write_all_context_entries([])
    before = _memory_files(manager)

    with pytest.raises(ValueError, match="stale"):
        manager.apply_promotion_plan(plan)

    assert _memory_files(manager) == before


@pytest.mark.parametrize("decision", ["apply", "reject"])
async def test_legacy_plan_without_revisions_cannot_consume_candidates(tmp_path: Path, decision):
    manager, _, plan = await _planned_memory(tmp_path)
    before = _memory_files(manager)
    legacy = replace(plan, candidate_revisions=())

    with pytest.raises(MemoryPromotionConflictError):
        getattr(manager, f"{decision}_promotion_plan")(legacy)

    assert _memory_files(manager) == before


async def test_apply_keeps_unrelated_additions_and_accepts_usage_updates(tmp_path: Path):
    manager, candidate, plan = await _planned_memory(tmp_path)
    manager.append_context("- New unrelated project fact", topic="project")
    assert manager.search("Candidate preference")
    manager.mark_proposed([candidate.id])
    unrelated = next(e for e in manager.read_all_context_entries() if e.id != candidate.id)

    assert manager.apply_promotion_plan(plan) == {"applied": 1, "consumed": 1}

    assert manager.read_core() == plan.new_core
    assert manager.read_all_context_entries() == [unrelated]


async def test_reject_checks_candidate_but_preserves_new_core(tmp_path: Path):
    manager, candidate, plan = await _planned_memory(tmp_path)
    manager.append_core("- Another saved core fact")
    saved_core = manager.memory_file.read_bytes()

    assert manager.reject_promotion_plan(plan) == {"rejected": 1}

    assert manager.memory_file.read_bytes() == saved_core
    assert manager.read_all_context_entries()[0].core_status == "rejected"


async def test_reject_does_not_mark_a_changed_candidate(tmp_path: Path):
    manager, candidate, plan = await _planned_memory(tmp_path)
    assert manager.apply_context_operations([{
        "action": "replace", "old": candidate.content, "new": "- Updated preference",
    }])
    before = _memory_files(manager)

    with pytest.raises(MemoryPromotionConflictError):
        manager.reject_promotion_plan(plan)

    assert _memory_files(manager) == before


def _event(candidate, plan):
    return MemoryProposalEvent(candidates=(MemoryPromotionCandidate(
        entry_id=candidate.id, content=candidate.content,
        hits=candidate.hits, confidence=candidate.confidence,
    ),), plan=plan)


def _wire_plan(plan):
    return {
        "currentCore": plan.current_core, "newCore": plan.new_core,
        "consumedEntryIds": list(plan.consumed_entry_ids), "rationale": plan.rationale,
        "candidateRevisions": dict(plan.candidate_revisions),
    }


@pytest.mark.parametrize("host", ["cli", "acp"])
async def test_host_approval_wait_preserves_successful_memory_write(
    tmp_path: Path, monkeypatch, capsys, host,
):
    manager, candidate, plan = await _planned_memory(tmp_path)
    entered = asyncio.Event()
    response = asyncio.get_running_loop().create_future()
    updates = []

    async def prompt(*args):
        entered.set()
        return await response

    async def ext_method(method, payload):
        assert method == "session/memory_proposal"
        assert payload["plan"] == _wire_plan(plan)
        return await prompt()

    async def send_update(update):
        updates.append(update)

    if host == "cli":
        monkeypatch.setattr("box_agent.cli_memory_proposal._prompt", prompt)
        negotiator = CLIMemoryProposalNegotiator(manager)
    else:
        negotiator = _MemoryProposalNegotiator(
            SimpleNamespace(ext_method=ext_method), "session", manager, send_update,
        )
    task = asyncio.create_task(negotiator.negotiate(_event(candidate, plan)))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        write = await MemoryWriteTool(manager).execute("- Saved during approval", category="core")
        assert write.success and "Saved during approval" in write.content
        assert not task.done()
        before = _memory_files(manager)
        response.set_result("apply" if host == "cli" else {"decision": "apply"})
        await asyncio.wait_for(task, 2)
        assert _memory_files(manager) == before
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    if host == "cli":
        output = capsys.readouterr().out
        assert MemoryPromotionConflictError.user_message in output
        assert "✓ 已应用" not in output
    else:
        assert len(updates) == 1
        assert updates[0].session_update == "agent_message_chunk"
        assert updates[0].content.text == MemoryPromotionConflictError.user_message
        assert updates[0].field_meta == {
            "memoryProposal": {"status": "stale", "code": "promotion_plan_stale"},
        }


@pytest.mark.parametrize("host", ["cli", "acp"])
async def test_cancelled_approval_wait_has_no_memory_writes(tmp_path: Path, monkeypatch, host):
    manager, candidate, plan = await _planned_memory(tmp_path)
    before = _memory_files(manager)
    entered = asyncio.Event()

    async def wait_for_host(*args):
        entered.set()
        await asyncio.Future()

    async def unexpected_update(update):
        raise AssertionError("Cancellation must not publish a stale/success notice")

    if host == "cli":
        monkeypatch.setattr("box_agent.cli_memory_proposal._prompt", wait_for_host)
        negotiator = CLIMemoryProposalNegotiator(manager)
    else:
        negotiator = _MemoryProposalNegotiator(
            SimpleNamespace(ext_method=wait_for_host), "session", manager, unexpected_update,
        )
    task = asyncio.create_task(negotiator.negotiate(_event(candidate, plan)))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert _memory_files(manager) == before


@pytest.mark.parametrize("revision", ["missing", "changed", "malformed"])
async def test_delayed_acp_apply_reports_revision_error(tmp_path: Path, revision):
    agent, manager = _make_agent(tmp_path)
    manager.write_core("- Existing preference")
    manager.write_context("- Candidate preference", topic="preferences")
    entries = manager.read_all_context_entries()
    plan = await manager.plan_promotion(entries, _make_planner_llm({
        "new_core": "- Existing preference\n- Candidate preference",
        "consumed_entry_ids": [entries[0].id], "rationale": "keep preference",
    }))
    raw = _wire_plan(plan)
    if revision == "missing":
        raw.pop("candidateRevisions")
    elif revision == "changed":
        manager.append_core("- Newer fact")
    else:
        raw["candidateRevisions"] = []
    before = _memory_files(manager)

    result = await agent.ext_method("memory_proposal_apply", {"plan": raw, "decision": "apply"})

    assert result == {"error": "invalid_plan" if revision == "malformed" else "promotion_plan_stale"}
    assert _memory_files(manager) == before


async def test_other_manager_cannot_write_between_validation_and_commit(tmp_path: Path, monkeypatch):
    manager, _, plan = await _planned_memory(tmp_path)
    other = MemoryManager(memory_dir=str(manager.memory_dir / ".." / "memory"))
    validated = threading.Event()
    release = threading.Event()
    appending = threading.Event()
    original = manager._validate_promotion_plan

    def pause_after_validation(*args, **kwargs):
        entries = original(*args, **kwargs)
        validated.set()
        assert release.wait(3)
        return entries

    def append():
        appending.set()
        other.append_core("- Concurrent second manager fact")

    monkeypatch.setattr(manager, "_validate_promotion_plan", pause_after_validation)
    apply = asyncio.create_task(asyncio.to_thread(manager.apply_promotion_plan, plan))
    append_task = None
    try:
        assert await asyncio.to_thread(validated.wait, 2)
        append_task = asyncio.create_task(asyncio.to_thread(append))
        assert await asyncio.to_thread(appending.wait, 2)
        await asyncio.sleep(0.03)
        assert not append_task.done()
    finally:
        release.set()
        await asyncio.wait_for(apply, 3)
        if append_task is not None:
            await asyncio.wait_for(append_task, 3)
    assert manager.read_core() == plan.new_core + "\n- Concurrent second manager fact"


async def test_cancelled_commit_waits_for_owned_io_before_returning(tmp_path: Path, monkeypatch):
    agent, manager = _make_agent(tmp_path)
    manager.write_context("- Candidate preference", topic="preferences")
    entries = manager.read_all_context_entries()
    plan = await manager.plan_promotion(entries, _make_planner_llm({
        "new_core": "- Candidate preference", "consumed_entry_ids": [entries[0].id], "rationale": "keep",
    }))
    entered = threading.Event()
    release = threading.Event()
    original = manager._validate_promotion_plan

    def pause_commit(*args, **kwargs):
        result = original(*args, **kwargs)
        entered.set()
        assert release.wait(3)
        return result

    monkeypatch.setattr(manager, "_validate_promotion_plan", pause_commit)
    task = asyncio.create_task(agent.ext_method("memory_proposal_apply", {
        "plan": _wire_plan(plan), "decision": "apply",
    }))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        await asyncio.sleep(0.03)
        assert not task.done()
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 3)
    assert manager.read_core() == plan.new_core
    assert manager.read_all_context_entries() == []


_LOCKED_WRITER = """
import sys
from box_agent.memory import MemoryManager
manager = MemoryManager(memory_dir=sys.argv[1])
with manager.context_transaction():
    print('locked', flush=True)
    if not sys.stdin.readline():
        raise SystemExit(1)
    manager.append_core('- Saved by another process')
"""


async def test_process_writer_finishes_before_promotion_revalidates(tmp_path: Path):
    manager, _, plan = await _planned_memory(tmp_path)
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", _LOCKED_WRITER, str(manager.memory_dir),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    applying = threading.Event()
    task = None

    def apply():
        applying.set()
        return manager.apply_promotion_plan(plan)

    try:
        assert (await asyncio.wait_for(process.stdout.readline(), 10)).strip() == b"locked"
        task = asyncio.create_task(asyncio.to_thread(apply))
        assert await asyncio.to_thread(applying.wait, 2)
        await asyncio.sleep(0.03)
        assert not task.done()
        process.stdin.write(b"release\n")
        await process.stdin.drain()
        stdout, stderr = await asyncio.wait_for(process.communicate(), 10)
        assert process.returncode == 0, stderr.decode("utf-8", errors="replace")
        with pytest.raises(MemoryPromotionConflictError):
            await asyncio.wait_for(task, 3)
    finally:
        if process.returncode is None:
            process.kill()
            await process.communicate()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
    assert manager.read_core() == "- Existing preference\n- Saved by another process"
    assert len(manager.read_all_context_entries()) == 1


async def test_file_lock_timeout_is_explicit_and_does_not_write(tmp_path: Path, monkeypatch):
    agent, manager = _make_agent(tmp_path)
    manager.write_context("- Candidate preference", topic="preferences")
    entries = manager.read_all_context_entries()
    plan = await manager.plan_promotion(entries, _make_planner_llm({
        "new_core": "- Candidate preference", "consumed_entry_ids": [entries[0].id], "rationale": "keep",
    }))
    from box_agent.session_log import _acquire_writer_lock, _release_writer_lock

    handle = _acquire_writer_lock(manager.memory_dir / ".memory.lock")
    before = _memory_files(manager)
    times = iter([0.0, 11.0])
    try:
        with monkeypatch.context() as context:
            context.setattr("box_agent.memory.monotonic", lambda: next(times))
            result = await agent.ext_method("memory_proposal_apply", {
                "plan": _wire_plan(plan), "decision": "apply",
            })
        assert result == {"error": "memory_transaction_busy"}
        assert _memory_files(manager) == before
    finally:
        _release_writer_lock(handle)


@pytest.mark.parametrize("host", ["cli", "acp"])
async def test_busy_commit_notifies_host_without_claiming_application(
    tmp_path: Path, monkeypatch, capsys, host,
):
    manager, candidate, plan = await _planned_memory(tmp_path)
    before = _memory_files(manager)
    updates = []

    def busy(plan):
        raise MemoryTransactionBusyError("Memory is being updated; try again later.")

    async def approve(*args):
        return "apply" if host == "cli" else {"decision": "apply"}

    async def send_update(update):
        updates.append(update)

    monkeypatch.setattr(manager, "apply_promotion_plan", busy)
    if host == "cli":
        monkeypatch.setattr("box_agent.cli_memory_proposal._prompt", approve)
        negotiator = CLIMemoryProposalNegotiator(manager)
    else:
        negotiator = _MemoryProposalNegotiator(
            SimpleNamespace(ext_method=approve), "session", manager, send_update,
        )
    await negotiator.negotiate(_event(candidate, plan))
    assert _memory_files(manager) == before
    if host == "cli":
        output = capsys.readouterr().out
        assert MemoryTransactionBusyError.user_message in output
        assert "✓ 已应用" not in output
    else:
        assert len(updates) == 1
        assert updates[0].content.text == MemoryTransactionBusyError.user_message
        assert updates[0].field_meta == {
            "memoryProposal": {"status": "busy", "code": "memory_transaction_busy"},
        }


async def test_planner_does_not_refresh_revision_after_model_wait(tmp_path: Path):
    manager, candidate, _ = await _planned_memory(tmp_path)
    llm = _make_planner_llm({
        "new_core": "- Existing preference\n- Candidate preference",
        "consumed_entry_ids": [candidate.id], "rationale": "original input",
    })
    response = llm.generate.return_value
    entered = asyncio.Event()
    release = asyncio.Event()

    async def generate(**kwargs):
        entered.set()
        await release.wait()
        return response

    llm.generate.side_effect = generate
    task = asyncio.create_task(manager.plan_promotion([candidate], llm))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        assert manager.apply_context_operations([{
            "action": "replace", "old": candidate.content, "new": "- Edited during model call",
        }])
    finally:
        release.set()
        plan = await asyncio.wait_for(task, 2)
    assert plan is not None
    before = _memory_files(manager)
    with pytest.raises(MemoryPromotionConflictError):
        manager.apply_promotion_plan(plan)
    assert _memory_files(manager) == before
