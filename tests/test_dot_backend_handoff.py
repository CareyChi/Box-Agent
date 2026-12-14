import asyncio
from contextlib import closing
from datetime import date, datetime, time, timedelta
import sys
from unittest.mock import AsyncMock

import pytest

from box_agent.api import ControlCommand
from box_agent.context_resources import ContextResourceLedger
from box_agent.retry import RetryConfig, async_retry
from box_agent.run_control import PermissionBroker, RunControl
from box_agent.schema import Message, TokenUsage
from box_agent.session_log import SessionLog
from box_agent.session_stats import ModelTokens, collect_session_stats
from box_agent.tool_result_storage import ToolResultStorage
from box_agent.tools.base import ToolResult, bind_tool_cancellation
from box_agent.tools.bash_tool import BackgroundShellManager, BashKillTool, BashOutputTool, BashTool
from box_agent.tools.engine.execution import PermissionChainCompleted, stream_tool_permission_chain
from box_agent.tools.engine.results import ToolResultPipelineInput, process_tool_result
from box_agent.tools.file.read_tool import ReadTool


@pytest.mark.parametrize("approved, text", [(True, "just inspect"), (False, "choose a different path"), (False, "  ")])
async def test_approval_feedback_reaches_permission_chain_and_model_result(tmp_path, approved, text):
    requests = asyncio.Queue()
    broker = PermissionBroker(run_id="run", on_request=requests.put)
    result = ToolResult(success=False, content="", error="permission required",
                        permission_request={"scope": "safety"})

    async def execute():
        async for record in stream_tool_permission_chain(
            result=result, permission_negotiator=broker, tool_name="fixture", tool=None,
            arguments={}, retry_offer_error=lambda: "approved; fixture has no tool",
        ):
            if isinstance(record, PermissionChainCompleted):
                return record

    pending = asyncio.create_task(execute())
    request = await requests.get()
    await broker.respond(ControlCommand.permission_response(request["request_id"], approved=approved, feedback=text))
    record = await pending
    assert record.policy_decision["decision"] == ("approved" if approved else "denied")
    assert "feedback" not in record.policy_decision and "feedback" not in request
    pipeline = dict(tool_call_id="call", tool_name="fixture", arguments={}, result=record.result,
                    visible_content=record.result.content, visible_error=record.result.error,
                    result_storage=ToolResultStorage(tmp_path / "results"))
    baseline = process_tool_result(ToolResultPipelineInput(messages=[], **pipeline))
    outcome = process_tool_result(ToolResultPipelineInput(messages=[], permission_feedback=record.feedback, **pipeline))
    if text.strip():
        assert outcome.model_content == baseline.model_content + "\n\nUser's additional permission instructions:\n" + text
    else:
        assert outcome.model_content == baseline.model_content


async def test_cancelled_permission_without_user_reply_has_no_feedback(tmp_path):
    requests = asyncio.Queue()
    broker = PermissionBroker(run_id="run", on_request=requests.put)
    pending = asyncio.create_task(broker.negotiate({"scope": "safety"}))
    request = await requests.get()
    broker.cancel()
    assert await pending is False
    assert not await broker.respond(ControlCommand.permission_response(
        request["request_id"], approved=False, feedback="late response",
    ))


async def test_read_receipt_keeps_user_feedback_after_adaptation(tmp_path):
    path = tmp_path / "source.txt"
    path.write_text("one line\n", encoding="utf-8")
    reader = ReadTool(str(tmp_path))
    messages = []
    ledger = ContextResourceLedger()
    for call_id, feedback in (("first", ()), ("second", ("check the first line",))):
        result = await reader.execute(str(path))
        assert result.success
        outcome = process_tool_result(ToolResultPipelineInput(
            messages=messages, tool_call_id=call_id, tool_name="read_file",
            arguments={"path": str(path)}, result=result, visible_content=result.content, visible_error=None,
            result_storage=ToolResultStorage(tmp_path / "results"), resource_ledger=ledger,
            permission_feedback=feedback,
        ))
    assert "Sources: first" in outcome.model_content
    assert outcome.model_content.endswith("User's additional permission instructions:\ncheck the first line")


async def test_retry_schedule_matches_sleep_and_does_not_replace_legacy_callback(monkeypatch):
    calls = []

    async def sleep(delay):
        calls.append(("sleep", delay))

    monkeypatch.setattr("box_agent.retry.asyncio.sleep", sleep)
    retry = async_retry(
        RetryConfig(max_retries=2, initial_delay=0.125, max_delay=1),
        on_retry=lambda exc, attempt: calls.append(("old", attempt)),
        on_retry_scheduled=lambda exc, attempt, maximum, delay: calls.append(("new", attempt, maximum, delay)),
    )
    action = retry(AsyncMock(side_effect=[ConnectionError("offline"), ConnectionError("offline"), "ok"]))
    assert await action() == "ok"
    assert [call[0] for call in calls] == ["old", "new", "sleep"] * 2
    assert [(calls[i][1], calls[i + 1][1:3], calls[i + 1][3] == calls[i + 2][1])
            for i in (0, 3)] == [(1, (1, 3), True), (2, (2, 3), True)]


def test_session_stats_empty_cross_day_models_and_corruption(tmp_path):
    home = tmp_path / "profile"
    workspace = tmp_path / "project"
    today = date.today()
    yesterday = today - timedelta(days=1)
    empty = collect_session_stats(workspace, home=home)
    assert empty.sessions == empty.messages == empty.skipped == 0 and len(empty.daily_tokens) == 7
    assert not home.exists()

    def mark(day):
        return int(datetime.combine(day, time(12)).timestamp() * 1000)

    def add_log(session_id, cwd):
        with closing(SessionLog.create(home / "sessions", session_id=session_id, cwd=cwd)) as log:
            for day, model, tokens in [(yesterday, "one", (8, 3)), (today, "two", (13, 7))]:
                ts = mark(day)
                log.append("request/header", {"header": {"config": {"model": model}}}, timestamp_ms=ts)
                log.append("user/message", {"role": "user", "content": "hello"}, surface_op="append", timestamp_ms=ts)
                data = Message(role="assistant", content="answer", usage=TokenUsage(
                    prompt_tokens=tokens[0], completion_tokens=tokens[1])).model_dump(mode="json")
                log.append("assistant/message", {"message": data}, surface_op="append", timestamp_ms=ts)
                log.append("assistant/message", {"message": data, "surfaceDerived": True},
                           surface_op="append", timestamp_ms=ts)
        return log.path

    path = add_log("target", workspace)
    other = add_log("other", tmp_path / "elsewhere")
    with other.open("ab") as stream:
        stream.write(b"not-json\n")
    bad = home / "sessions" / "bad" / "session.jsonl"
    bad.parent.mkdir()
    bad.write_bytes(b"not-json\n")
    before = path.read_bytes()
    stats = collect_session_stats(workspace, home=home)
    assert (stats.sessions, stats.messages, stats.skipped, stats.active_days) == (1, 4, 1, 2)
    assert stats.tokens_by_model == {"one": ModelTokens(8, 3), "two": ModelTokens(13, 7)}
    assert stats.daily_tokens[yesterday] == 11 and stats.daily_tokens[today] == 20
    assert path.read_bytes() == before


async def test_foreground_transfer_keeps_identity_streams_and_stopped_record(tmp_path, monkeypatch):
    control = RunControl()
    tool = BashTool(str(tmp_path), process_owner_id="transfer-owner")
    gate = tmp_path / "go"
    ready = tmp_path / "ready"
    code = (
        "import pathlib, sys, time\n"
        "print('before', flush=True); print('stderr-before', file=sys.stderr, flush=True)\n"
        f"pathlib.Path({str(ready)!r}).touch()\n"
        f"while not pathlib.Path({str(gate)!r}).exists(): time.sleep(.01)\n"
        "print('after', flush=True); time.sleep(25)\n"
    )

    async def spawn(*args, **kwargs):
        from box_agent.tools.bash_tool import create_owned_windows_subprocess
        options = dict(stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        if sys.platform == "win32":
            process = await create_owned_windows_subprocess(sys.executable, "-c", code, **options)
        else:
            process = await asyncio.create_subprocess_exec(sys.executable, "-c", code, start_new_session=True, **options)
        return process

    monkeypatch.setattr(tool, "_create_subprocess", spawn)
    assert not control.request_background()
    with bind_tool_cancellation(lambda: control.cancelled, control):
        run = asyncio.create_task(tool.execute("echo fixture"))
        try:
            for _ in range(400):
                if ready.exists():
                    break
                if run.done():
                    pytest.fail(str(run.result().error))
                await asyncio.sleep(.01)
            with bind_tool_cancellation(lambda: True):
                assert ready.exists() and control.request_background()
            result = await asyncio.wait_for(run, timeout=3)
            assert result.success and result.lifetime == "runtime"
            assert not control.request_background()
            shell = BackgroundShellManager.get(result.bash_id, "transfer-owner")
            assert shell is not None
            control.request_cancel()
            assert shell.process.returncode is None and not control.request_background()
            gate.touch()
            for _ in range(200):
                if shell._output.received_bytes >= len(b"before\nstderr-before\nafter\n"):
                    break
                await asyncio.sleep(.01)
            stopped = await BashKillTool("transfer-owner").execute(result.bash_id)
            assert stopped.success and shell.status == "terminated"
            polled = await BashOutputTool("transfer-owner").execute(result.bash_id)
            assert sorted(polled.stdout.splitlines()) == ["after", "before", "stderr-before"]
            assert (await BashOutputTool("transfer-owner").execute(result.bash_id)).stdout == ""
            assert BackgroundShellManager.get(result.bash_id, "transfer-owner") is shell
        finally:
            if not run.done():
                run.cancel()
                await asyncio.gather(run, return_exceptions=True)
            await BackgroundShellManager.terminate_owner("transfer-owner")


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("stream", [False, True])
async def test_provider_retries_report_the_exact_sleep(monkeypatch, provider, stream):
    import httpx
    from box_agent.llm.anthropic_client import AnthropicClient
    from box_agent.llm.openai_client import OpenAIClient
    from box_agent.retry import RetryExhaustedError

    exc = httpx.RemoteProtocolError("peer closed connection")
    scheduled = []
    sleeps = []
    client_class = OpenAIClient if provider == "openai" else AnthropicClient
    client = client_class(api_key="fixture", api_base="http://127.0.0.1:9", model="fixture",
                          retry_config=RetryConfig(max_retries=2, initial_delay=0.125, max_delay=1))
    client.retry_scheduled_callback = lambda *args: scheduled.append(args)

    async def sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    if not stream:
        monkeypatch.setattr(client, "_make_api_request", AsyncMock(side_effect=exc))
    elif provider == "anthropic":
        def fail_stream(**kwargs):
            raise exc
        monkeypatch.setattr(client.client.messages, "stream", fail_stream)
    else:
        monkeypatch.setattr(client.client.chat.completions.with_raw_response, "create", AsyncMock(side_effect=exc))
    messages = [Message(role="user", content="hello")]
    try:
        if stream:
            with pytest.raises(httpx.RemoteProtocolError):
                async for _ in client.generate_stream(messages):
                    pass
        else:
            with pytest.raises(RetryExhaustedError):
                await client.generate(messages)
        assert [(error, attempt, limit) for error, attempt, limit, _ in scheduled] == [(exc, 1, 3), (exc, 2, 3)]
        assert [delay for _, _, _, delay in scheduled] == sleeps
    finally:
        await client.client.close()


async def test_timed_out_foreground_command_cannot_be_moved_later(tmp_path):
    control = RunControl()
    owner = "foreground-timeout"
    tool = BashTool(str(tmp_path), process_owner_id=owner)
    command = "sleep 10" if tool.command_is_posix else "Start-Sleep -Seconds 10"
    with bind_tool_cancellation(lambda: control.cancelled, control):
        result = await asyncio.wait_for(tool.execute(command, timeout=1), 8)
    assert not result.success and "timed out after 1 seconds" in result.error
    assert not control.request_background()
    assert not BackgroundShellManager.get_available_ids(owner)
