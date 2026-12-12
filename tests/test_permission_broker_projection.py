import asyncio

import pytest

from box_agent.events import PermissionRequestEvent
from box_agent.run_control import PermissionBroker
from box_agent.tools.engine.execution import _permission_event_kwargs


@pytest.mark.parametrize("fields", [
    {"operation": "edit", "diff": "-old\n+新内容\n"},
    {"operation": "write", "diff": ""},
    {},
])
async def test_broker_matches_tool_event_and_rejects_duplicate(fields):
    broker = PermissionBroker(run_id="run", on_request=lambda _: pytest.fail("unexpected fallback"))
    events = []
    broker.set_event_sink(events.append)
    request = dict(request_id="req", tool_call_id="call", scope="filesystem",
                   requested_scope="workspace", reason="edit", **fields)
    pending = asyncio.create_task(broker.negotiate(request))
    await asyncio.sleep(0)
    try:
        expected = PermissionRequestEvent(tool_call_id="call", request_id="req",
                                          **_permission_event_kwargs(request))
        assert events == [expected]
        assert (expected.operation, expected.diff) == (fields.get("operation"), fields.get("diff"))
        with pytest.raises(ValueError, match="already pending"):
            await broker.negotiate({**request, "diff": "other"})
        assert events == [expected]
    finally:
        broker.cancel()
    assert await pending is False
    assert await broker.negotiate(request) is False
    assert events == [expected]
