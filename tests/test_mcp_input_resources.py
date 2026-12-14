import asyncio
import base64
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import threading

from PIL import Image
import pytest

from box_agent.api.input import UserInput
from box_agent.input_images import MAX_INPUT_IMAGES
from box_agent.input_preparation import prepare_user_input
from box_agent.mcp_input_resources import (
    MAX_RESOURCE_BLOB, MAX_RESOURCE_TEXT, SessionResourceStore,
    freeze_mcp_resources, has_mcp_resources, resource_references,
)
from box_agent.project_mcp import ProjectMCPError
from box_agent.schema import Message
from box_agent.session_log import SessionLog
from box_agent.tools.permissions import CapabilityPolicy, GrantStore, PermissionEngine


@contextmanager
def mcp_error(code):
    with pytest.raises(ProjectMCPError) as caught:
        yield
    assert caught.value.code == code


class ResourceRuntime:
    def __init__(self, resources):
        self.resources = resources
        self.calls = []

    async def read_resource(self, server, uri):
        self.calls.append((server, uri))
        response = self.resources[server, uri]
        if isinstance(response, BaseException):
            raise response
        return deepcopy(response)


def text_resource(text, *, uri="fixture://document", mime="text/plain"):
    return {"uri": uri, "mimeType": mime, "text": text}


def blob_resource(raw, *, uri="fixture://binary", mime="application/octet-stream"):
    return {"uri": uri, "mimeType": mime, "blob": base64.b64encode(raw).decode("ascii")}


def image_bytes(format="PNG"):
    output = BytesIO()
    Image.new("RGB", (3, 2), (15, 80, 160)).save(output, format=format)
    return output.getvalue()


@pytest.fixture
def resources(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log = SessionLog.create(tmp_path / "sessions", session_id="resource-fixture", cwd=workspace)
    grants = GrantStore()
    store = SessionResourceStore(log, grant_store=grants)
    engine = PermissionEngine(CapabilityPolicy(session_workspace_root=str(workspace)), workspace, grants)
    yield workspace, log, grants, store, engine
    store.close()
    log.close()


def prepared(value, workspace):
    value = UserInput.text(value, input_id="fixture-input") if isinstance(value, str) else value
    return prepare_user_input(value, workspace)


def saved_files(store):
    return sorted(path.name for path in store.root.iterdir()) if store.root.exists() else []


@pytest.mark.parametrize(("text", "expected"), [
    ("read @docs:fixture://one", [("docs", "fixture://one")]),
    ('read @"docs:fixture://one with spaces" next', [("docs", "fixture://one with spaces")]),
    ("@docs:fixture://one\n@other:fixture://two", [("docs", "fixture://one"), ("other", "fixture://two")]),
    ("@C:/folder/file.txt", []), (r"@C:\folder\file.txt", []),
    ('@"C:/folder with space/file.txt"', []),
    ("person@example.test:443", []), ("word@docs:fixture://one", []),
    ("@ordinary-file.txt", []),
])
def test_resource_reference_boundaries_and_quoted_uri(text, expected):
    assert [(server, uri) for _, server, uri in resource_references(text)] == expected
    assert has_mcp_resources(UserInput.text(text)) is bool(expected)


async def test_ordered_blocks_and_original_fingerprint_are_preserved(resources):
    workspace, _, _, store, _ = resources
    value = UserInput((
        {"type": "text", "text": "before @docs:fixture://one after"},
        {"type": "image", "mimeType": "image/png", "data": base64.b64encode(image_bytes()).decode("ascii")},
        {"type": "text", "text": '@"docs:fixture://two with spaces" tail'},
    ), input_id="ordered-input")
    record, images = prepared(value, workspace)
    original_image = deepcopy(record["blocks"][1])
    runtime = ResourceRuntime({
        ("docs", "fixture://one"): {"contents": [text_resource("first frozen\n正文")]},
        ("docs", "fixture://two with spaces"): {"contents": [text_resource("second frozen")]},
    })
    batch = await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert record["fingerprint"] == value.fingerprint()
    assert record["id"] == "ordered-input"
    assert record["blocks"] == [
        {"type": "text", "text": "before "},
        {"type": "text", "text": "[MCP resource docs:fixture://one]"},
        {"type": "text", "text": "first frozen\n正文"},
        {"type": "text", "text": " after"},
        original_image,
        {"type": "text", "text": "[MCP resource docs:fixture://two with spaces]"},
        {"type": "text", "text": "second frozen"},
        {"type": "text", "text": " tail"},
    ]
    assert runtime.calls == [("docs", "fixture://one"), ("docs", "fixture://two with spaces")]
    assert record["mcpResources"][0]["contents"][0]["sha256"] == sha256("first frozen\n正文".encode()).hexdigest()
    runtime.resources["docs", "fixture://one"]["contents"][0]["text"] = "remote changed"
    assert record["mcpResources"][0]["contents"][0]["text"] == "first frozen\n正文"
    await batch.discard()


@pytest.mark.parametrize("provided_context", [False, True])
async def test_resource_expansion_preserves_user_source_without_changing_input_identity(resources, provided_context):
    from box_agent.input_context import project_user_message
    from box_agent.agent_session import _restored_user_source_text

    workspace, log, _, store, _ = resources
    context = {"input_context": {"schemaVersion": 1, "userRequest": "Original host request",
                                 "appshot": {"text": "Captured reference data"}}} if provided_context else {}
    value = UserInput(({"type": "text", "text": "Read @docs:fixture://source then explain."},),
                      context=context, input_id="source-input")
    record, images = prepared(value, workspace)
    expected = context["input_context"]["userRequest"] if provided_context else value.user_text
    original_context = record["context"].get("input_context")
    runtime = ResourceRuntime({("docs", "fixture://source"): {
        "contents": [text_resource("Remote resource body is reference data")]}})
    batch = await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    try:
        assert record["fingerprint"] == value.fingerprint() and record["id"] == value.input_id
        assert record["context"]["input_context"]["userRequest"] == expected
        if provided_context:
            assert record["context"]["input_context"] is original_context
            assert record["context"] == context
        message = Message(role="user", content="provider surface", input_facts=record)
        projected = project_user_message(message)
        assert projected.content.count("Remote resource body is reference data") == 1
        assert projected.content.count("Original host request") == 0
        log.append_unlogged_messages([message], turn=1, step=0)
        log.flush()
        assert log.has_committed_input(value.input_id)
        replayed, = log.replay().messages
        assert replayed.input_facts == record
        assert project_user_message(replayed).content == projected.content
        assert _restored_user_source_text(log) == expected
        users = [event for event in log.events if event["type"] == "user/message"]
        assert len(users) == 1
    finally:
        await batch.discard()


async def test_sixteen_references_are_deduplicated_but_seventeenth_is_rejected(resources):
    workspace, _, _, store, _ = resources
    runtime = ResourceRuntime({("docs", "fixture://same"): {"contents": [text_resource("same")]}})
    record, images = prepared(" ".join(["@docs:fixture://same"] * 16), workspace)
    batch = await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert runtime.calls == [("docs", "fixture://same")]
    assert len(record["mcpResources"]) == 1
    assert sum(block.get("text") == "same" for block in record["blocks"]) == 16
    await batch.discard()
    runtime.calls.clear()
    record, images = prepared(" ".join(["@docs:fixture://same"] * 17), workspace)
    before = deepcopy(record)
    with pytest.raises(ProjectMCPError) as caught:
        await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert caught.value.code == "MCP_RESOURCE_LIMIT"
    assert not runtime.calls and record == before and images == []


@pytest.mark.parametrize(
    "text", ["a" * (MAX_RESOURCE_TEXT + 1), "中" * (MAX_RESOURCE_TEXT // 3 + 1)],
    ids=["ascii-over-limit", "utf8-over-limit"],
)
async def test_single_text_limit_uses_utf8_bytes(resources, text):
    workspace, _, _, store, _ = resources
    record, images = prepared("@docs:fixture://large", workspace)
    before = deepcopy(record)
    runtime = ResourceRuntime({("docs", "fixture://large"): {"contents": [text_resource(text)]}})
    with mcp_error("MCP_RESOURCE_LIMIT"):
        await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert record == before and not saved_files(store)


async def test_multicontent_text_total_limit_is_not_a_per_uri_limit(resources):
    workspace, _, _, store, _ = resources
    record, images = prepared("@docs:fixture://many", workspace)
    contents = [text_resource("a" * MAX_RESOURCE_TEXT)] * 4
    runtime = ResourceRuntime({("docs", "fixture://many"): {"contents": contents}})
    batch = await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert sum(item["size"] for item in record["mcpResources"][0]["contents"]) == 4 * MAX_RESOURCE_TEXT
    await batch.discard()
    record, images = prepared("@docs:fixture://many", workspace)
    runtime.resources["docs", "fixture://many"] = {"contents": [*contents, text_resource("x")]}
    with mcp_error("MCP_RESOURCE_LIMIT"):
        await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert not saved_files(store)


async def test_repeated_text_is_read_once_but_counted_at_every_projected_occurrence(resources):
    workspace, _, _, store, _ = resources
    runtime = ResourceRuntime({("docs", "fixture://same"): {"contents": [text_resource("a" * MAX_RESOURCE_TEXT)]}})
    record, images = prepared(" ".join(["@docs:fixture://same"] * 4), workspace)
    batch = await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert runtime.calls == [("docs", "fixture://same")]
    await batch.discard()
    runtime.calls.clear()
    record, images = prepared(" ".join(["@docs:fixture://same"] * 5), workspace)
    before = deepcopy(record)
    with mcp_error("MCP_RESOURCE_LIMIT"):
        await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert runtime.calls == [("docs", "fixture://same")]
    assert record == before


async def test_blob_length_is_checked_before_base64_decoding(resources, monkeypatch):
    workspace, _, _, store, _ = resources
    record, images = prepared("@docs:fixture://huge", workspace)
    runtime = ResourceRuntime({("docs", "fixture://huge"): {"contents": [{
        "uri": "fixture://huge", "blob": "A" * (4 * ((MAX_RESOURCE_BLOB + 2) // 3) + 1),
    }]}})
    def unexpected_decode(*args, **kwargs):
        pytest.fail("oversized encoded input reached the decoder")
    monkeypatch.setattr("box_agent.mcp_input_resources.base64.b64decode", unexpected_decode)
    with mcp_error("MCP_RESOURCE_LIMIT"):
        await freeze_mcp_resources(record, images, runtime=runtime, store=store)


@pytest.mark.parametrize("encoded", ["not base64!", "AAAA\n", "中文", "A"])
async def test_malformed_base64_is_explicitly_rejected(resources, encoded):
    workspace, _, _, store, _ = resources
    record, images = prepared("@docs:fixture://bad", workspace)
    runtime = ResourceRuntime({("docs", "fixture://bad"): {"contents": [{"uri": "fixture://bad", "blob": encoded}]}})
    with mcp_error("MCP_RESOURCE_INVALID"):
        await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert not saved_files(store)


async def test_decoded_blob_and_aggregate_limits(resources):
    workspace, _, _, store, _ = resources
    record, images = prepared("@docs:fixture://limit", workspace)
    oversized = blob_resource(b"a" * (MAX_RESOURCE_BLOB + 1))
    # The final quantum has the same encoded length as an 8 MiB blob.
    assert len(oversized["blob"]) == 4 * ((MAX_RESOURCE_BLOB + 2) // 3)
    runtime = ResourceRuntime({("docs", "fixture://limit"): {"contents": [oversized]}})
    with mcp_error("MCP_RESOURCE_LIMIT"):
        await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    runtime.resources["docs", "fixture://limit"] = {"contents": [
        blob_resource(b"a" * MAX_RESOURCE_BLOB), blob_resource(b"b" * MAX_RESOURCE_BLOB), blob_resource(b"c"),
    ]}
    with mcp_error("MCP_RESOURCE_LIMIT"):
        await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert not saved_files(store)


@pytest.mark.parametrize("text_first", [False, True])
@pytest.mark.parametrize("over_limit", [False, True], ids=["16-MiB", "17-MiB"])
async def test_text_and_blobs_share_the_decoded_payload_limit(resources, text_first, over_limit):
    workspace, _, _, store, _ = resources
    record, images = prepared("@docs:fixture://mixed", workspace)
    text = text_resource("t" * MAX_RESOURCE_TEXT)
    contents = [blob_resource(b"a" * MAX_RESOURCE_BLOB),
                blob_resource(b"b" * (MAX_RESOURCE_BLOB if over_limit else MAX_RESOURCE_BLOB - MAX_RESOURCE_TEXT))]
    contents.insert(0 if text_first else len(contents), text)
    runtime = ResourceRuntime({("docs", "fixture://mixed"): {"contents": contents}})
    before = deepcopy(record)
    if over_limit:
        with mcp_error("MCP_RESOURCE_LIMIT"):
            await freeze_mcp_resources(record, images, runtime=runtime, store=store)
        assert record == before and images == []
    else:
        batch = await freeze_mcp_resources(record, images, runtime=runtime, store=store)
        assert len(batch.references) == 2
        assert len(record["mcpResources"][0]["contents"]) == 3
        await batch.discard()
    assert not saved_files(store)


async def test_repeated_blob_uri_is_counted_once_but_distinct_uris_do_not_get_hash_discount(resources):
    workspace, _, _, store, _ = resources
    content = blob_resource(b"a" * MAX_RESOURCE_BLOB)
    runtime = ResourceRuntime({("docs", f"fixture://{index}"): {"contents": [content]} for index in range(3)})
    record, images = prepared(" ".join(["@docs:fixture://0"] * 3), workspace)
    batch = await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert runtime.calls == [("docs", "fixture://0")] and len(batch.references) == 1
    await batch.discard()
    record, images = prepared(" ".join(f"@docs:fixture://{index}" for index in range(3)), workspace)
    with mcp_error("MCP_RESOURCE_LIMIT"):
        await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert not saved_files(store)


@pytest.mark.parametrize("content", [
    {"text": "two variants", "blob": ""}, {"text": 3}, {"blob": 3},
    {"text": "invalid mime", "mimeType": None},
])
async def test_invalid_content_shapes_are_rejected_without_partial_input(resources, content):
    workspace, _, _, store, _ = resources
    record, images = prepared("@docs:fixture://invalid", workspace)
    before = deepcopy(record)
    runtime = ResourceRuntime({("docs", "fixture://invalid"): {"contents": [content]}})
    with mcp_error("MCP_RESOURCE_INVALID"):
        await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert record == before and images == [] and not saved_files(store)


async def test_binary_snapshot_uses_hash_path_and_only_exact_read_permission(resources):
    workspace, _, grants, store, engine = resources
    raw = b"\xff\x00\x80not-utf8\r\n"
    uri = "fixture://../../outside/custom-name.txt"
    record, images = prepared(f"@docs:{uri}", workspace)
    runtime = ResourceRuntime({("docs", uri): {"contents": [blob_resource(raw, uri="file:///outside.txt", mime="text/plain")]}})
    batch = await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    reference, = batch.references
    digest = sha256(raw).hexdigest()
    assert reference == {"type": "blob", "contentRef": f"resources/{digest}", "sha256": digest,
                         "size": len(raw), "mimeType": "text/plain"}
    assert not saved_files(store)
    await batch.publish()
    path = store.root / digest
    assert path.read_bytes() == raw and store.verify(reference) == path
    assert grants.input_resource_access(path, "read") is False
    batch.accept()
    await batch.discard()
    assert path.read_bytes() == raw
    assert engine.check("filesystem.read", {"path": str(path)}).allowed
    assert not engine.check("filesystem.write", {"path": str(path)}).allowed
    other = store.root / "unaccepted"
    other.write_bytes(raw)
    assert not engine.check("filesystem.read", {"path": str(other)}).allowed
    assert not engine.check("filesystem.read", {"path": str(store.root)}).allowed
    link = next(block for block in record["blocks"] if block["type"] == "resource_link")
    assert link["uri"] == path.as_uri() and link["name"] == digest
    assert "files" not in record["context"] and not images
    path.write_bytes(b"changed")
    assert not engine.check("filesystem.read", {"path": str(path)}).allowed
    with mcp_error("MCP_RESOURCE_UNAVAILABLE"):
        store.verify(reference)


async def test_reopened_store_restores_only_hash_verified_references(resources):
    workspace, log, _, store, _ = resources
    record, images = prepared("@docs:fixture://persisted", workspace)
    runtime = ResourceRuntime({("docs", "fixture://persisted"): {"contents": [blob_resource(b"persisted")]}})
    batch = await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    await batch.publish()
    batch.accept()
    await batch.discard()
    path = store.verify(batch.references[0])
    store.close()
    restored_grants = GrantStore()
    reopened = SessionResourceStore(log, grant_store=restored_grants)
    try:
        reopened.restore([Message(role="user", content="frozen", input_facts=record)])
        assert restored_grants.input_resource_access(path, "read") is True
        path.write_bytes(b"changed persisted data")
        with mcp_error("MCP_RESOURCE_UNAVAILABLE"):
            reopened.restore([Message(role="user", content="frozen", input_facts=record)])
    finally:
        reopened.close()


async def test_direct_sdk_temporary_store_is_released_on_close(tmp_path):
    store = SessionResourceStore()
    root = store.root
    try:
        record, images = prepared("@docs:fixture://temporary", tmp_path)
        runtime = ResourceRuntime({("docs", "fixture://temporary"): {"contents": [blob_resource(b"temporary")]}})
        batch = await freeze_mcp_resources(record, images, runtime=runtime, store=store)
        await batch.publish()
        batch.accept()
        await batch.discard()
        assert saved_files(store) == [sha256(b"temporary").hexdigest()]
    finally:
        store.close()
    assert not root.exists()


async def test_shared_blob_reservations_keep_other_preparation_and_accepted_data(resources):
    workspace, _, _, store, _ = resources
    runtime = ResourceRuntime({("docs", "fixture://same"): {"contents": [blob_resource(b"same")]}})
    batches = []
    for _ in range(2):
        record, images = prepared("@docs:fixture://same", workspace)
        batches.append(await freeze_mcp_resources(record, images, runtime=runtime, store=store))
    await asyncio.gather(*(batch.publish() for batch in batches))
    await batches[0].discard()
    assert saved_files(store) == [sha256(b"same").hexdigest()]
    batches[1].accept()
    await batches[1].discard()
    assert saved_files(store) == [sha256(b"same").hexdigest()]


@pytest.mark.parametrize(("format", "mime"), [("PNG", "image/png"), ("JPEG", "image/jpeg")])
async def test_valid_images_keep_exact_bytes_and_inline_indices(resources, format, mime):
    workspace, _, _, store, _ = resources
    raw = image_bytes(format)
    value = UserInput(({"type": "image", "mimeType": "image/png", "data": base64.b64encode(image_bytes()).decode()},
                       {"type": "text", "text": "@docs:fixture://image"}))
    record, images = prepared(value, workspace)
    runtime = ResourceRuntime({("docs", "fixture://image"): {"contents": [blob_resource(raw, mime=mime)]}})
    batch = await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert len(images) == 2
    assert base64.b64decode(images[1]["data"]) == raw
    assert images[1]["media_type"] == mime
    assert record["mcpResources"][0]["contents"][0]["imageIndex"] == 1
    assert [block["imageIndex"] for block in record["blocks"] if block["type"] == "image"] == [0, 1]
    assert not batch.references and not saved_files(store)
    await batch.discard()


async def test_mixed_inline_file_and_mcp_images_keep_their_projected_occurrences(tmp_path, monkeypatch):
    from box_agent.agent_session import AgentSession
    from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
    from box_agent.input_context import project_user_message
    from box_agent.input_images import ImageAttachmentContext
    from box_agent.session_context import HostBindings, SessionOptions
    from tests.test_command_entrypoints import Model

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "home"))
    work = tmp_path / "work"
    work.mkdir()

    def colored(color):
        output = BytesIO()
        Image.new("RGB", (3, 2), color).save(output, format="PNG")
        return output.getvalue()

    inline, local, remote = [colored(color) for color in ((0, 255, 0), (255, 0, 0), (0, 0, 255))]
    path = work / "red.png"
    path.write_bytes(local)
    config = Config(llm=LLMConfig(api_key="fixture"), agent=AgentConfig(enable_memory=False),
                    tools=ToolsConfig(enable_mcp=False, enable_skills=False))
    session = await AgentSession.open(config=config,
        options=SessionOptions(profile="cli", workspace_dir=work),
        host=HostBindings(llm_client=Model(), tools=[], system_prompt="Fixed policy."))
    runtime = ResourceRuntime({("docs", "fixture://blue"): {"contents": [blob_resource(remote, mime="image/png")]}})

    async def prepare_local(paths, text):
        assert paths == [str(path)]
        return ImageAttachmentContext("Local red attachment", [{"type": "input_image", "media_type": "image/png",
            "data": base64.b64encode(local).decode()}])

    monkeypatch.setattr(session.agent.project_mcp, "read_resource", runtime.read_resource)
    try:
        monkeypatch.setattr(session.agent, "_input_image_preparer", prepare_local, raising=False)
        value = UserInput((
            {"type": "image", "mimeType": "image/png", "data": base64.b64encode(inline).decode()},
            {"type": "resource_link", "uri": path.as_uri(), "name": "red.png", "mimeType": "image/png"},
            {"type": "text", "text": "Compare @docs:fixture://blue with @docs:fixture://blue"},
        ), input_id="mixed-images")
        await session.add_user_input(value)
        message = next(message for message in session.agent.messages if message.input_facts)
        record = message.input_facts
        assert record["resourceImages"] == {path.as_uri(): 2}
        assert [image["sha256"] for image in record["images"]] == [sha256(raw).hexdigest() for raw in (inline, remote, local)]
        projected = project_user_message(message).content
        ids = [part["imageId"] for part in projected if part["type"] == "input_image_reference"]
        assert ids == [record["images"][index]["imageId"] for index in (0, 2, 1, 1)]
        assert runtime.calls == [("docs", "fixture://blue")]
    finally:
        await session.aclose()


@pytest.mark.parametrize(("raw", "mime"), [(b"not an image", "image/png"), (image_bytes(), "image/jpeg"), (image_bytes(), "image/webp")])
async def test_invalid_image_content_and_mime_are_rejected(resources, raw, mime):
    workspace, _, _, store, _ = resources
    record, images = prepared("@docs:fixture://image", workspace)
    runtime = ResourceRuntime({("docs", "fixture://image"): {"contents": [blob_resource(raw, mime=mime)]}})
    with pytest.raises(ValueError):
        await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert images == [] and not saved_files(store)


async def test_image_occurrence_limit_includes_duplicates_and_existing_images(resources):
    workspace, _, _, store, _ = resources
    image = blob_resource(image_bytes(), mime="image/png")
    runtime = ResourceRuntime({("docs", "fixture://pair"): {"contents": [image, image]}})
    record, images = prepared(" ".join(["@docs:fixture://pair"] * 10), workspace)
    batch = await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert sum(block["type"] == "image" for block in record["blocks"]) == MAX_INPUT_IMAGES
    assert len(images) == 2 and len(runtime.calls) == 1
    await batch.discard()
    record, images = prepared(UserInput((
        {"type": "image", "mimeType": "image/png", "data": image["blob"]},
        {"type": "text", "text": " ".join(["@docs:fixture://pair"] * 10)},
    )), workspace)
    before, before_images = deepcopy(record), deepcopy(images)
    with mcp_error("MCP_RESOURCE_LIMIT"):
        await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert record == before and images == before_images


async def test_failure_after_an_image_leaves_no_partial_input_or_files(resources):
    workspace, _, _, store, _ = resources
    path = workspace / "local.png"
    path.write_bytes(image_bytes())
    record, images = prepared(UserInput((
        {"type": "resource_link", "uri": path.as_uri(), "name": "local.png", "mimeType": "image/png"},
        {"type": "text", "text": "@docs:fixture://image @docs:fixture://fail"},
    )), workspace)
    before = deepcopy(record)
    runtime = ResourceRuntime({
        ("docs", "fixture://image"): {"contents": [blob_resource(image_bytes(), mime="image/png")]},
        ("docs", "fixture://fail"): ProjectMCPError("MCP_RESOURCE_READ_FAILED", "fixture failure"),
    })
    with mcp_error("MCP_RESOURCE_READ_FAILED"):
        await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    assert record == before and images == [] and not saved_files(store)


async def test_cancellation_stops_current_read_and_discards_unaccepted_blobs(resources):
    workspace, _, _, store, _ = resources
    entered, cleaned = asyncio.Event(), asyncio.Event()
    record, images = prepared("@docs:fixture://blob @docs:fixture://wait", workspace)
    before = deepcopy(record)

    class WaitingRuntime(ResourceRuntime):
        async def read_resource(self, server, uri):
            if uri.endswith("wait"):
                entered.set()
                try:
                    await asyncio.Future()
                finally:
                    cleaned.set()
            return await super().read_resource(server, uri)

    runtime = WaitingRuntime({("docs", "fixture://blob"): {"contents": [blob_resource(b"staged only")]}})
    task = asyncio.create_task(freeze_mcp_resources(record, images, runtime=runtime, store=store))
    await asyncio.wait_for(entered.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert cleaned.is_set() and record == before and images == [] and not saved_files(store)


async def test_overall_timeout_uses_sixty_second_contract_and_cleans_preparation(resources, monkeypatch):
    import box_agent.mcp_input_resources as module

    workspace, _, _, store, _ = resources
    record, images = prepared("@docs:fixture://wait", workspace)
    before = deepcopy(record)
    observed = []
    timeout = module.loader_timeout

    def short_timeout(seconds):
        observed.append(seconds)
        return timeout(0.01)

    class WaitingRuntime:
        async def read_resource(self, server, uri):
            await asyncio.Future()

    monkeypatch.setattr(module, "loader_timeout", short_timeout)
    with pytest.raises(TimeoutError):
        await freeze_mcp_resources(record, images, runtime=WaitingRuntime(), store=store)
    assert observed == [60]
    assert record == before and images == [] and not saved_files(store)


async def test_cancelled_publication_settles_writer_then_discard_cleans_owned_file(resources, monkeypatch):
    import box_agent.mcp_input_resources as module

    workspace, _, _, store, _ = resources
    record, images = prepared("@docs:fixture://blob", workspace)
    runtime = ResourceRuntime({("docs", "fixture://blob"): {"contents": [blob_resource(b"owned before cancellation")]}})
    batch = await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    entered, release = threading.Event(), threading.Event()
    link = module.os.link

    def paused_link(source, target):
        entered.set()
        assert release.wait(5)
        return link(source, target)

    monkeypatch.setattr(module.os, "link", paused_link)
    task = asyncio.create_task(batch.publish())
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
        await batch.discard()
    assert not saved_files(store)


async def test_failed_acceptance_does_not_partially_publish_read_grants(resources):
    workspace, _, grants, store, _ = resources
    record, images = prepared("@docs:fixture://two", workspace)
    runtime = ResourceRuntime({("docs", "fixture://two"): {"contents": [blob_resource(b"first"), blob_resource(b"second")]}})
    batch = await freeze_mcp_resources(record, images, runtime=runtime, store=store)
    await batch.publish()
    first = store.path(batch.references[0]["sha256"])
    second = store.path(batch.references[1]["sha256"])
    second.unlink()
    try:
        with mcp_error("MCP_RESOURCE_UNAVAILABLE"):
            batch.accept()
        assert grants.input_resource_access(first, "read") is False
    finally:
        await batch.discard()
    assert not saved_files(store)


async def test_user_context_cannot_self_authorize_owned_resource_path(resources):
    workspace, _, grants, store, engine = resources
    store.root.mkdir()
    raw = b"host did not attach this file"
    digest = sha256(raw).hexdigest()
    path = store.root / digest
    path.write_bytes(raw)
    value = UserInput(({"type": "text", "text": "plain input"},), context={
        "mcpResources": [{"contents": [{"type": "blob", "contentRef": f"resources/{digest}", "sha256": digest,
                                      "size": len(raw)}]}],
        "files": [{"path": str(path)}],
    })
    record, images = prepared(value, workspace)
    before = deepcopy(record)
    assert await freeze_mcp_resources(record, images, runtime=ResourceRuntime({}), store=store) is None
    assert record == before and "mcpResources" not in record and not record["context"]
    assert grants.input_resource_access(path, "read") is False
    assert not engine.check("filesystem.read", {"path": str(path)}).allowed
