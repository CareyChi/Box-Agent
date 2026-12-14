"""Background polling checks real progress before reducing repeated empty replies."""

import asyncio
import shlex
import sys

import pytest

from box_agent.tools.bash_tool import BashKillTool, BashOutputTool, BashTool
from box_agent.tools.model_tool_context import reset_model_tool_context, set_model_tool_context
from tests.test_bash_background_output import make_shell, manager


async def wait_until(predicate):
    async def wait():
        while not predicate():
            await asyncio.sleep(0.01)
    await asyncio.wait_for(wait(), 10)


async def poll_in_turn(tool, shell_id, turn, *, count=1, session="fixture", filter_str=None):
    token = set_model_tool_context(model="fixture", max_output_tokens=1024,
                                  session_id=session, turn_id=turn)
    try:
        return [await tool.execute(shell_id, filter_str=filter_str) for _ in range(count)]
    finally:
        reset_model_tool_context(token)


async def test_poll_scope_changes_restart_the_empty_sequence(manager):
    first, second = make_shell("first"), make_shell("second")
    manager.add(first)
    manager.add(second)
    tool = BashOutputTool("owner")
    results = await poll_in_turn(tool, "first", "one", count=20)
    assert sum("Three consecutive checks" in result.content for result in results) == 1
    assert "Three consecutive checks" in results[2].content
    assert all(len(result.content) <= 160 for result in results[3:])
    assert all(result.stdout == "" and result.success for result in results)
    assert "automatic" not in results[2].content.lower()
    for shell_id, turn, session, filter_str in (
        ("first", "two", "fixture", None),
        ("second", "two", "fixture", None),
        ("first", "two", "fixture", None),
        ("first", "two", "peer", None),
        ("first", "two", "peer", "changed-filter"),
    ):
        result, = await poll_in_turn(tool, shell_id, turn, session=session, filter_str=filter_str)
        assert "Three consecutive checks" not in result.content
        assert "Wait before calling" not in result.content
    tool.process_owner_id = "peer-owner"
    assert not (await tool.execute("first")).success
    assert set(BashOutputTool().parameters["properties"]) == {"bash_id", "filter_str"}


async def test_filtered_and_partial_bytes_reset_empty_polling_before_text_is_visible(manager):
    shell = make_shell()
    manager.add(shell)
    tool = BashOutputTool("owner")
    await poll_in_turn(tool, shell.bash_id, "one", count=5, filter_str="keep")
    payload = "discard 中文\n".encode("utf-8")
    shell._output.append(payload)
    result, = await poll_in_turn(tool, shell.bash_id, "one", filter_str="keep")
    assert result.stdout == "" and "Wait before calling" not in result.content
    assert shell._output.consumed_bytes == shell._output.received_bytes == len(payload)
    results = await poll_in_turn(tool, shell.bash_id, "one", count=3, filter_str="keep")
    assert "Three consecutive checks" in results[-1].content
    shell._output.append("partial 中文".encode("utf-8"))
    result, = await poll_in_turn(tool, shell.bash_id, "one", filter_str="keep")
    assert result.stdout == "" and "Three consecutive checks" not in result.content
    assert shell._output.consumed_bytes == len(payload)
    assert shell._output.received_bytes > shell._output.consumed_bytes
    shell._output.finish()
    shell.update_status(False, 7)
    result, = await poll_in_turn(tool, shell.bash_id, "one")
    assert result.stdout == "partial 中文" and result.exit_code == 7
    for result in await poll_in_turn(tool, shell.bash_id, "one", count=5):
        assert "Three consecutive checks" not in result.content and "still running" not in result.content


async def test_cancelled_poll_does_not_consume_pending_output(manager):
    shell = make_shell()
    manager.add(shell)
    shell.add_output("retained after cancelled poll")
    tool = BashOutputTool("owner")
    pending = asyncio.create_task(tool.execute(shell.bash_id))
    await asyncio.sleep(0)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert shell._output.consumed_bytes == 0
    assert (await tool.execute(shell.bash_id)).stdout == "retained after cancelled poll"


@pytest.mark.parametrize("exit_code", [0, 7])
async def test_real_background_process_recovers_after_twenty_empty_polls(tmp_path, manager, exit_code):
    script = tmp_path / "poll fixture 中文.py"
    ready, data, finish = (tmp_path / name for name in ("ready", "data", "finish"))
    script.write_text(
        "import pathlib,sys,time\n"
        f"ready,data,finish=map(pathlib.Path, {list(map(str, (ready, data, finish)))!r})\n"
        "ready.touch()\n"
        "while not finish.exists():\n"
        "    if data.exists():\n"
        "        payload=data.read_bytes()\n"
        "        data.unlink()\n"
        "        sys.stdout.buffer.write(payload)\n"
        "        sys.stdout.buffer.flush()\n"
        "    time.sleep(0.01)\n"
        "sys.stdout.buffer.write(b'FINAL_UNTERMINATED_OUTPUT')\n"
        "sys.stdout.buffer.flush()\n"
        f"raise SystemExit({exit_code})\n", encoding="utf-8",
    )
    owner = BashTool(workspace_dir=str(tmp_path), process_owner_id="real-poll-owner", non_interactive=True)
    arguments = (sys.executable, str(script))
    # PowerShell 的隐式失败返回 1；显式转交原进程的退出码才能验证轮询结果。
    command = (shlex.join(arguments) if owner.command_is_posix else
               "& " + " ".join("'" + value.replace("'", "''") + "'" for value in arguments)
               + "; exit $LASTEXITCODE")
    started = await owner.execute(command, run_in_background=True, lifetime="runtime")
    assert started.success, started.error
    shell = manager.get(started.bash_id, "real-poll-owner")
    tool = BashOutputTool("real-poll-owner")
    try:
        await wait_until(ready.exists)
        results = await poll_in_turn(tool, shell.bash_id, "real-turn", count=20)
        assert sum("Three consecutive checks" in result.content for result in results) == 1
        assert all(len(result.content) <= 160 for result in results[3:])
        assert shell._output.received_bytes == shell._output.consumed_bytes == 0
        payload = "discard 中文\n".encode("utf-8")
        data.write_bytes(payload)
        await wait_until(lambda: shell._output.received_bytes == len(payload))
        filtered, = await poll_in_turn(tool, shell.bash_id, "real-turn", filter_str="keep")
        assert filtered.stdout == "" and "Three consecutive checks" not in filtered.content
        assert shell._output.consumed_bytes == len(payload)
        results = await poll_in_turn(tool, shell.bash_id, "real-turn", count=3, filter_str="keep")
        assert "Three consecutive checks" in results[-1].content
        finish.touch()
        await wait_until(lambda: shell.status != "running")
        final, = await poll_in_turn(tool, shell.bash_id, "real-turn")
        assert final.stdout == "FINAL_UNTERMINATED_OUTPUT" and final.exit_code == exit_code
        assert shell.status == ("completed" if exit_code == 0 else "failed")
        assert shell._output.received_bytes == shell._output.consumed_bytes == len(payload) + len(final.stdout)
    finally:
        await BashKillTool("real-poll-owner").execute(shell.bash_id)
