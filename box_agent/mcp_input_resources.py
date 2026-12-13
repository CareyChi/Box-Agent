"""Freeze ordinary MCP resources into ordered, session-owned input facts."""

from __future__ import annotations

import asyncio
import base64
from copy import deepcopy
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
import tempfile
from threading import RLock

from .input_images import MAX_INPUT_IMAGES
from .project_mcp import ProjectMCPError
from .session_log import SessionLog, run_session_io


MAX_RESOURCE_TEXT = 1024 * 1024
MAX_RESOURCE_BLOB = 8 * 1024 * 1024
_REFERENCE = re.compile(r'(?<![\w@])@(?:"([^"\r\n]+)"|([^\s]+))')
_resource_owner = ContextVar("input_resource_owner", default=None)


@contextmanager
def bind_input_resources(store):
    token = _resource_owner.set(store)
    try:
        yield
    finally:
        _resource_owner.reset(token)


def input_resource_access(path, operation):
    owner = _resource_owner.get()
    if owner is None:
        return None
    decision = owner.grant_store.input_resource_access(Path(path).resolve(), operation)
    return False if owner.closed and decision is not None else decision


class InputResourceEvents:
    def __init__(self, events, store):
        self.events, self.store = events.__aiter__(), store

    def __aiter__(self):
        return self

    async def __anext__(self):
        with bind_input_resources(self.store):
            return await self.events.__anext__()

    async def aclose(self):
        if close := getattr(self.events, "aclose", None):
            with bind_input_resources(self.store):
                await close()


def resource_references(text):
    for match in _REFERENCE.finditer(text):
        value = match[1] if match[1] is not None else match[2]
        if re.match(r"^[a-zA-Z]:[\\/]", value) or ":" not in value:
            continue
        server, uri = value.split(":", 1)
        if server and uri:
            yield match, server, uri


def has_mcp_resources(value):
    return any(next(resource_references(block["text"]), None) is not None
               for block in value.blocks if block["type"] == "text")


class SessionResourceStore:
    def __init__(self, session_log=None, *, grant_store=None):
        self._temporary = (None if isinstance(session_log, SessionLog)
                           else tempfile.TemporaryDirectory(prefix="box-agent-resources-"))
        self.root = (Path(self._temporary.name) if self._temporary else session_log.path.parent / "resources").absolute()
        self._parent = self.root.parent.resolve()
        self._lock = RLock()
        self._accepted: set[str] = set()
        self._reserved: dict[str, int] = {}
        self._created: set[str] = set()
        self.closed = False
        from .tools.permissions import GrantStore
        self.grant_store = grant_store if grant_store is not None else GrantStore()
        self.grant_store.register_input_resource_root(self.root)

    def path(self, digest):
        if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
            raise ProjectMCPError("MCP_RESOURCE_INVALID", "Invalid resource digest")
        target = self.root / digest
        if self.root.is_symlink() or self.root.parent.resolve() != self._parent or target.is_symlink():
            raise ProjectMCPError("MCP_RESOURCE_INVALID", "Resource store path changed")
        return target

    def _read(self, reference):
        digest = reference.get("sha256")
        if reference.get("contentRef") != f"resources/{digest}":
            raise ProjectMCPError("MCP_RESOURCE_INVALID", "Invalid resource content reference")
        path = self.path(digest)
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_RESOURCE_BLOB or info.st_nlink != 1:
                    raise ValueError("invalid file")
                data = stream.read(MAX_RESOURCE_BLOB + 1)
            if len(data) != reference.get("size") or sha256(data).hexdigest() != digest:
                raise ValueError("content hash mismatch")
        except (OSError, ValueError) as error:
            raise ProjectMCPError("MCP_RESOURCE_UNAVAILABLE", "Saved MCP resource content is unavailable or changed") from error
        return path, data

    def verify(self, reference):
        return self._read(reference)[0]

    def accept(self, references):
        with self._lock:
            if self.closed:
                raise ProjectMCPError("MCP_OWNER_CLOSED", "Resource owner is closed")
            verified = [(reference, self.verify(reference)) for reference in references]
            for reference, path in verified:
                self._accepted.add(reference["sha256"])
                if self.grant_store is not None:
                    self.grant_store.register_input_resource(path, reference["sha256"])

    def restore(self, messages):
        references = [content for message in messages for resource in (message.input_facts or {}).get("mcpResources", [])
                      for content in resource.get("contents", []) if content.get("type") == "blob"]
        self.accept(references)
        for message in messages:
            if message.input_facts is not None:
                rebind_resource_links(message.input_facts, self)

    def close(self):
        self.closed = True
        if self._temporary is not None:
            self._temporary.cleanup()


class PreparedResourceBatch:
    def __init__(self, store):
        self.store = store
        self._staged: dict[str, bytes] = {}
        self.references = []
        self._published = False
        self._accepted = False
        self._reservations = set()

    def add(self, raw, mime):
        digest = sha256(raw).hexdigest()
        self._staged[digest] = raw
        reference = {"type": "blob", "contentRef": f"resources/{digest}", "sha256": digest,
                     "size": len(raw), "mimeType": mime}
        self.references.append(reference)
        return reference

    def _publish(self):
        with self.store._lock:
            if self.store.closed:
                raise ProjectMCPError("MCP_OWNER_CLOSED", "Resource owner is closed")
            self.store.root.mkdir(parents=True, exist_ok=True)
            self._published = True
            for digest, raw in self._staged.items():
                self.store._reserved[digest] = self.store._reserved.get(digest, 0) + 1
                self._reservations.add(digest)
                path = self.store.path(digest)
                reference = {"sha256": digest, "contentRef": f"resources/{digest}", "size": len(raw)}
                if path.exists():
                    self.store.verify(reference)
                    continue
                fd, temporary = tempfile.mkstemp(prefix=".prepare-", dir=self.store.root)
                try:
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(raw)
                        stream.flush()
                        os.fsync(stream.fileno())
                    try:
                        os.link(temporary, path)
                        self.store._created.add(digest)
                    except FileExistsError:
                        self.store.verify(reference)
                finally:
                    os.unlink(temporary)
            for reference in self.references:
                self.store.verify(reference)

    async def publish(self):
        await run_session_io(self._publish)

    def accept(self):
        self.store.accept(self.references)
        self._accepted = True

    def _discard(self):
        with self.store._lock:
            if self._published:
                for digest in self._reservations:
                    remaining = max(0, self.store._reserved.get(digest, 0) - 1)
                    self.store._reserved[digest] = remaining
                    if not remaining and digest not in self.store._accepted and digest in self.store._created:
                        path = self.store.path(digest)
                        if path.exists() and sha256(path.read_bytes()).hexdigest() == digest:
                            path.unlink()
                        self.store._created.discard(digest)
            self._staged.clear()
            self._reservations.clear()

    async def discard(self):
        await run_session_io(self._discard)


def rebind_resource_links(record, store):
    digests = {content["sha256"] for resource in record.get("mcpResources", [])
               for content in resource.get("contents", []) if content.get("type") == "blob"}
    for block in record.get("blocks", []):
        if block.get("type") == "resource_link" and block.get("sha256") in digests:
            block["uri"] = store.path(block["sha256"]).as_uri()


def copy_session_resources(source_log, target_log, events):
    """Copy saved facts' verified attachments without consulting an MCP server."""
    copied = deepcopy(events)
    records = []

    def collect(value):
        if isinstance(value, dict):
            facts = value.get("input_facts")
            if isinstance(facts, dict):
                records.append(facts)
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)

    collect(copied)
    source, target = SessionResourceStore(source_log), SessionResourceStore(target_log)
    batch = PreparedResourceBatch(target)
    try:
        for record in records:
            for resource in record.get("mcpResources", []):
                for reference in resource.get("contents", []):
                    if reference.get("type") == "blob":
                        _, raw = source._read(reference)
                        batch.add(raw, reference["mimeType"])
            rebind_resource_links(record, target)
        if batch.references:
            batch._publish()
            batch.accept()
        return copied
    finally:
        batch._discard()


async def freeze_mcp_resources(record, images, *, runtime, store):
    references = [(index, match, server, uri) for index, block in enumerate(record["blocks"])
                  if block["type"] == "text" for match, server, uri in resource_references(block["text"])]
    if not references:
        return None
    if len(references) > 16:
        raise ProjectMCPError("MCP_RESOURCE_LIMIT", "At most 16 MCP resource references are accepted per input")
    batch = PreparedResourceBatch(store)
    values = {}
    staged_images = []
    totals = {"text": 0, "payload": 0}
    try:
        async with loader_timeout(60):
            for _, _, server, uri in references:
                if (server, uri) in values:
                    continue
                response = await runtime.read_resource(server, uri)
                frozen = []
                for content in response["contents"]:
                    mime = content.get("mimeType", "application/octet-stream")
                    if not isinstance(mime, str) or len(mime) > 256:
                        raise ProjectMCPError("MCP_RESOURCE_INVALID", "Resource MIME type is invalid")
                    if isinstance(content.get("text"), str) and "blob" not in content:
                        text = content["text"]
                        if len(text) > MAX_RESOURCE_TEXT:
                            raise ProjectMCPError("MCP_RESOURCE_LIMIT", "Resource text exceeds 1 MiB")
                        raw = text.encode("utf-8")
                        totals["text"] += len(raw)
                        if len(raw) > MAX_RESOURCE_TEXT or totals["text"] > 4 * MAX_RESOURCE_TEXT:
                            raise ProjectMCPError("MCP_RESOURCE_LIMIT", "Resource text exceeds the input limit")
                        frozen.append({"type": "text", "text": text, "mimeType": mime, "size": len(raw), "sha256": sha256(raw).hexdigest()})
                    elif isinstance(content.get("blob"), str) and "text" not in content:
                        encoded = content["blob"]
                        if len(encoded) > 4 * ((MAX_RESOURCE_BLOB + 2) // 3):
                            raise ProjectMCPError("MCP_RESOURCE_LIMIT", "Resource blob exceeds 8 MiB")
                        try:
                            raw = base64.b64decode(encoded, validate=True)
                        except ValueError as error:
                            raise ProjectMCPError("MCP_RESOURCE_INVALID", "Resource blob is not valid base64") from error
                        if len(raw) > MAX_RESOURCE_BLOB:
                            raise ProjectMCPError("MCP_RESOURCE_LIMIT", "Resource blob exceeds 8 MiB")
                        if mime.startswith("image/"):
                            from .image_store import SessionImageStore
                            SessionImageStore._dimensions(raw, {"media_type": mime})
                            if len(images) + len(staged_images) + len(record.get("resourceImages", {})) >= MAX_INPUT_IMAGES:
                                raise ProjectMCPError("MCP_RESOURCE_LIMIT", "Resource images exceed the input image limit")
                            frozen.append({"type": "image", "mimeType": mime, "sha256": sha256(raw).hexdigest(), "imageIndex": len(images) + len(staged_images)})
                            staged_images.append({"type": "input_image", "media_type": mime, "data": encoded})
                        else:
                            frozen.append(batch.add(raw, mime))
                    else:
                        raise ProjectMCPError("MCP_RESOURCE_INVALID", "Resource content must contain exactly one text or blob value")
                    totals["payload"] += len(raw)
                    if totals["payload"] > 2 * MAX_RESOURCE_BLOB:
                        raise ProjectMCPError("MCP_RESOURCE_LIMIT", "Resource contents exceed the 16 MiB input limit")
                values[server, uri] = {"server": server, "uri": uri, "contents": frozen}
        image_occurrences = sum(content["type"] == "image" for _, _, server, uri in references
                                for content in values[server, uri]["contents"])
        original_images = sum(block["type"] == "image" for block in record["blocks"]) + len(record.get("resourceImages", {}))
        if image_occurrences + original_images > MAX_INPUT_IMAGES:
            raise ProjectMCPError("MCP_RESOURCE_LIMIT", "Resource images exceed the input image limit")
        projected_text_bytes = sum(content["size"] for _, _, server, uri in references
                                   for content in values[server, uri]["contents"] if content["type"] == "text")
        if projected_text_bytes > 4 * MAX_RESOURCE_TEXT:
            raise ProjectMCPError("MCP_RESOURCE_LIMIT", "Resource text exceeds the input limit")
        ordered = []
        for index, block in enumerate(record["blocks"]):
            current = [item for item in references if item[0] == index]
            if not current:
                ordered.append(block)
                continue
            offset = 0
            for _, match, server, uri in current:
                if match.start() > offset:
                    ordered.append({"type": "text", "text": block["text"][offset:match.start()]})
                ordered.append({"type": "text", "text": f"[MCP resource {server}:{uri}]"})
                for content in values[server, uri]["contents"]:
                    if content["type"] == "text":
                        ordered.append({"type": "text", "text": content["text"]})
                    elif content["type"] == "image":
                        ordered.append(dict(content))
                    else:
                        path = store.path(content["sha256"])
                        ordered.append({"type": "resource_link", "uri": path.as_uri(), "name": content["sha256"],
                                        "mimeType": content["mimeType"], "size": content["size"], "sha256": content["sha256"]})
                offset = match.end()
            if offset < len(block["text"]):
                ordered.append({"type": "text", "text": block["text"][offset:]})
        original = record.get("commandInvocation", {}).get("originalInput", record)
        record["context"].setdefault("input_context", {
            "schemaVersion": 1,
            "userRequest": "\n".join(block["text"] for block in original["blocks"] if block["type"] == "text"),
        })
        record["blocks"] = ordered
        record["mcpResources"] = list(values.values())
        if staged_images:
            record["resourceImages"] = {uri: index + len(staged_images)
                                        for uri, index in record.get("resourceImages", {}).items()}
        images.extend(staged_images)
        return batch
    except BaseException:
        await batch.discard()
        raise


def loader_timeout(seconds):
    from .tools.mcp_loader import _timeout
    return _timeout(seconds)
