"""Context-selected images retain their exact bytes through the SDK boundary."""

import base64
import io
import json

import httpx
from openai import AsyncOpenAI
from PIL import Image
import pytest

from box_agent.llm.image_payload import RequestBodyTooLargeError, inspect_image_request, request_body_bytes
from box_agent.llm.llm_wrapper import LLMClient, SessionBoundLLM
from box_agent.llm.openai_client import OpenAIClient
from box_agent.image_context import ImageContext
from box_agent.tools.image_inspection_tool import ImageInspectionTool
from box_agent.tools.browser_capture import CAPTURE_SETUP
from box_agent.schema import FunctionCall, LLMProvider, Message, ToolCall


def _message() -> Message:
    image = Image.new("RGB", (173, 99), "navy")
    output = io.BytesIO()
    image.save(output, format="PNG")
    return Message(role="user", content=[
        {"type": "text", "text": "历史截图，请保留坐标。"},
        {"type": "input_image", "media_type": "image/png",
         "data": base64.b64encode(output.getvalue()).decode("ascii"),
         "width": 173, "height": 99, "preserve_image_bytes": True},
    ])


async def _client(limit, captured):
    async def handle(request):
        body = json.loads(request.content)
        captured.append((len(request.content), body))
        stream = body.get("stream", False)
        response = {
            "id": "test", "created": 1, "model": "vision",
            "object": "chat.completion.chunk" if stream else "chat.completion",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "delta" if stream else "message": {"role": "assistant", "content": "seen"}}],
        }
        if stream:
            return httpx.Response(200, text="data: " + json.dumps(response) + "\n\ndata: [DONE]\n\n",
                                  headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=response)

    client = OpenAIClient(api_key="test", api_base="https://example.test/v1", model="vision")
    await client.client.close()
    client.max_request_body_bytes = limit
    client.client = AsyncOpenAI(api_key="test", base_url=client.api_base, max_retries=0,
                               http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    return client


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_preflight_matches_wire_without_consuming_override_or_changing_images(stream):
    captured = []
    client = await _client(100_000, captured)
    message = _message()
    original = message.model_dump()
    tools = [{"name": "probe", "description": "完整工具描述",
              "input_schema": {"type": "object", "properties": {}}}]
    client.set_ephemeral_max_output_tokens(123456)
    try:
        first = client.preflight_image_request([message], tools, stream=stream)
        assert first == client.preflight_image_request([message], tools, stream=stream)
        assert client._ephemeral_max_output_tokens == 123456
        assert captured == []
        assert first["fits"] and first["transforms"] == []
        if stream:
            _ = [event async for event in client.generate_stream([message], tools)]
        else:
            await client.generate([message], tools)
    finally:
        await client.client.close()
    size, body = captured[0]
    assert size == first["body_bytes"]
    assert body["max_tokens"] == 123456
    assert body["messages"][0]["content"][1] == {
        "type": "image_url", "image_url": {
            "url": "data:image/png;base64," + message.content[1]["data"]},
    }
    assert message.model_dump() == original


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_selected_images_are_rejected_instead_of_reencoded_when_body_still_exceeds_limit(stream):
    captured = []
    client = await _client(300, captured)
    message = _message()
    try:
        metrics = client.preflight_image_request([message], stream=stream)
        assert not metrics["fits"]
        assert metrics["image_count"] == 1
        with pytest.raises(RequestBodyTooLargeError) as error:
            if stream:
                _ = [event async for event in client.generate_stream([message])]
            else:
                await client.generate([message])
        assert error.value.metrics["transforms"] == []
    finally:
        await client.client.close()
    assert captured == []


@pytest.mark.asyncio
async def test_session_bound_wrapper_exposes_preflight_and_token_fallback_reserve():
    llm = LLMClient(api_key="test", api_base="https://example.test/v1", model="vision",
                    provider=LLMProvider.OPENAI, max_request_body_bytes=100_000)
    try:
        bound = SessionBoundLLM(llm)
        first = bound.preflight_image_request([_message()])
        assert first["required_body_bytes"] > first["body_bytes"]
        llm._client._max_completion_token_bindings.add((llm.api_base, llm.model))
        retry = bound.preflight_image_request([_message()])
        assert retry["body_bytes"] == first["required_body_bytes"]
        assert retry["token_parameter_reserve_bytes"] == 0
    finally:
        await llm.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_retained_inspection_keeps_wire_prefix_until_request_budget_evicts_image(stream):
    captured = []
    client = await _client(100_000, captured)
    client.capabilities = {"image_input": True}
    context = ImageContext()
    invocation = ToolCall(id="inspect-1", type="function", function=FunctionCall(
        name="inspect_images", arguments={"image_paths": ["old.png"]},
    ))
    messages = [Message(role="system", content="Finish the task."), Message(role="user", content="Inspect then write."),
                Message(role="assistant", content="", tool_calls=[invocation]),
                Message(role="tool", name="inspect_images", tool_call_id="inspect-1", content="Snapshot loaded.")]
    context.register(messages[-1], [_message().content[1]], source="image_inspect")

    async def send(projection):
        if stream:
            _ = [event async for event in client.generate_stream(projection.messages)]
        else:
            await client.generate(projection.messages)

    try:
        first = context.prepare(messages, llm=client)
        await send(first)
        response = Message(role="assistant", content="Written image findings.")
        context.mark_response(response)
        messages.extend([response, Message(role="user", content="Continue writing.")])
        second = context.prepare(messages, llm=client)
        await send(second)
        response = Message(role="assistant", content="More text written.")
        context.mark_response(response)
        messages.extend([response, Message(role="user", content="Finish with text.")])
        third = context.prepare(messages, llm=client)
        await send(third)
        # Without an explicit round limit, a lower request budget still
        # removes the image while keeping the history before its source intact.
        required = third.manifest["requestSize"]["required_body_bytes"]
        client.max_request_body_bytes = required * 100 // 95 - 1
        evicted = context.prepare(messages, llm=client)
        assert evicted.blocked_reason is None
        await send(evicted)
    finally:
        await client.client.close()

    first_body, second_body, third_body, evicted_body = [body for _, body in captured]
    assert second_body["messages"][:len(first_body["messages"])] == first_body["messages"]
    assert third_body["messages"][:len(second_body["messages"])] == second_body["messages"]
    assert first_body["messages"][0] == second_body["messages"][0] == evicted_body["messages"][0]
    image_index = next(index for index, message in enumerate(first_body["messages"])
                       if isinstance(message["content"], list))
    first_image = first_body["messages"][image_index]["content"][1]["image_url"]
    assert first_image == second_body["messages"][image_index]["content"][1]["image_url"]
    assert first_image == third_body["messages"][image_index]["content"][1]["image_url"]
    assert evicted_body["messages"][:image_index] == first_body["messages"][:image_index]
    assert all(isinstance(message["content"], str) for message in evicted_body["messages"])
    assert evicted.manifest["evicted"][0]["reason"] == "provider_body_limit"
    assert first.manifest["encodedBytes"] == second.manifest["encodedBytes"] == third.manifest["encodedBytes"]
    assert len(captured) == 4


@pytest.mark.parametrize("extra", [False, True])
def test_preflight_byte_sizes_match_full_serialization_with_escaping_and_repeated_blocks(extra):
    url = {"type": "image_url", "image_url": {"url": 'https://x/"\n\\图'}}
    block = {"type": "image", "source": {"type": "base64", "data": "YWJjZA=="}}
    messages = [{"role": "user", "content": [url, block, url, {"type": "text", "text": "文"}]}]
    params = {"model": "m", "messages": messages, "extra_headers": {"ignored": "none"}}
    if extra:
        params.update(messages=[], extra_body={"messages": messages, "other": 7})
    original = json.dumps(params)
    actual = request_body_bytes(params)
    metrics = inspect_image_request(params, 30_000_000)
    assert metrics["body_bytes"] == actual
    assert metrics["image_count"] == 3
    delta = 2 * (len(json.dumps(url["image_url"]["url"], ensure_ascii=False).encode()) - 2) + 8
    assert metrics["non_image_bytes"] == actual - delta
    assert json.dumps(params) == original


@pytest.mark.asyncio
@pytest.mark.parametrize("region,mime", [(None, "image/jpeg"), ((320, 200), "image/png")])
async def test_native_qa_capture_reaches_sdk_once_with_original_bytes(tmp_path, region, mime):
    namespace = {}
    exec(CAPTURE_SETUP, namespace)
    captures = []

    def send(method, params):
        if method == "Page.getLayoutMetrics":
            return {"cssVisualViewport": {"clientWidth": 1600, "clientHeight": 900, "pageX": 0, "pageY": 0}}
        if method == "Runtime.evaluate":
            return {"result": {"value": 1}}
        assert method == "Page.captureScreenshot"
        clip = params["clip"]
        dimensions = tuple(round(clip[k] * clip["scale"]) for k in ["width", "height"])
        output = io.BytesIO()
        options = {"quality": params["quality"]} if "quality" in params else {}
        Image.new("RGB", dimensions, "navy").save(output, format=params["format"].upper(), **options)
        captures.append(output.getvalue())
        return {"data": base64.b64encode(captures[-1]).decode()}

    filename = "preview.jpg" if region is None else "detail.png"
    (tmp_path / filename).write_bytes(namespace["box_capture"](send, region=region))
    tool = ImageInspectionTool(None, workspace_dir=str(tmp_path), allow_full_access=False, native_supported=True)
    result = await tool.execute([filename], "Inspect layout")
    assert result.success, result.error
    call = ToolCall(id="qa", type="function", function=FunctionCall(
        name=tool.name, arguments={"image_paths": [filename], "question": "Inspect layout"}))
    messages = [Message(role="user", content="Check the page."),
                Message(role="assistant", content="", tool_calls=[call]),
                Message(role="tool", name=tool.name, tool_call_id="qa", content=result.content)]
    context = ImageContext()
    context.register(messages[-1], result.image_content, source=result.image_source)
    requests = []
    client = await _client(30_000_000, requests)
    client.capabilities = {"image_input": True}
    try:
        projection = context.prepare(messages, llm=client)
        _ = [event async for event in client.generate_stream(projection.messages)]
    finally:
        await client.client.close()
    [(size, body)] = requests
    assert size == projection.manifest["requestSize"]["body_bytes"]
    [url] = [b["image_url"]["url"] for m in body["messages"] if isinstance(m.get("content"), list)
             for b in m["content"] if b["type"] == "image_url"]
    header, data = url.split(",", 1)
    assert header == "data:" + mime + ";base64"
    assert [base64.b64decode(data)] == captures
