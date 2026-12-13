"""Shared input preparation, before any history mutation or model request."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4
from urllib.parse import urlsplit
from urllib.request import url2pathname

from .api.input import UserInput
from .input_images import MAX_INPUT_IMAGES
from .input_resources import normalize_file_inputs


@dataclass
class PreparedUserInput:
    record: dict[str, Any]
    images: list[dict[str, Any]]
    invocation: Any = None
    resources: Any = None
    deduplicated: bool = False
    original_input: UserInput | None = None

    async def publish(self):
        if self.resources is not None:
            await self.resources.publish()

    def accept(self):
        if self.resources is not None:
            self.resources.accept()

    async def close(self):
        if self.resources is not None:
            await self.resources.discard()


async def invocable_command_catalog(agent):
    from .custom_commands import aload_command_catalog
    from .llm.invocation_policy import bind_invocation_model

    loader = agent.skill_runtime.loader
    catalog = await aload_command_catalog(agent.workspace_dir,
        skill_names=loader.list_skills() if loader is not None else ())
    result = catalog.list()
    allowed = []
    for definition in catalog.definitions:
        try:
            bind_invocation_model(agent.llm, model=definition.model,
                thinking_enabled=agent.thinking_enabled, default_thinking_enabled=agent.default_thinking_enabled,
                tools=tuple(agent.tools.values()))
        except ValueError as error:
            result["diagnostics"].append({"name": definition.name,
                "source": {"scope": definition.source, "path": definition.source_path},
                "revision": definition.revision, "code": "COMMAND_MODEL_UNAVAILABLE", "message": str(error)})
        else:
            allowed.append(definition.to_dict())
    result["commands"] = allowed
    return catalog, result


async def aprepare_user_input(value, agent, *, local_reply=None, active=False,
                              command_invocation=None, explicit_skill_invocation=False) -> PreparedUserInput:
    """Check raw identity before freezing command definitions and remote resources."""
    from .custom_commands import aload_command_catalog
    from .llm.invocation_policy import bind_invocation_model
    from .mcp_input_resources import freeze_mcp_resources

    value = UserInput.text(value) if isinstance(value, str) else value
    if not isinstance(value, UserInput):
        raise TypeError("input must be a string or UserInput")
    existing = agent.accepted_input(value)
    if existing is not None:
        return PreparedUserInput(deepcopy(existing), [], deduplicated=True, original_input=value)
    await agent._ensure_project_services()
    invocation = None
    effective = value
    if local_reply is None and not explicit_skill_invocation:
        loader = agent.skill_runtime.loader
        skills = loader.list_skills() if loader is not None else ()
        if command_invocation is not None:
            from .custom_commands import CommandInvocation, CommandError
            invocation = CommandInvocation.from_snapshot(command_invocation)
            if invocation.original_fingerprint != value.fingerprint():
                raise ValueError("Command invocation does not match the original input")
            frozen_id = invocation.original_input.input_id
            if frozen_id is not None and value.input_id is not None and frozen_id != value.input_id:
                raise ValueError("Command invocation input identity changed")
            if frozen_id != value.input_id:
                snapshot = invocation.snapshot()
                snapshot["originalInput"]["input_id"] = value.input_id
                snapshot["expandedInput"]["input_id"] = value.input_id
                invocation = CommandInvocation.from_snapshot(snapshot)
            if active and invocation.requires_new_turn:
                raise CommandError("COMMAND_REQUIRES_NEW_TURN", "This command requires a new turn")
        else:
            catalog = await aload_command_catalog(agent.workspace_dir, skill_names=skills)
            invocation = catalog.resolve(value, active=active)
        if invocation is not None:
            bind_invocation_model(agent.llm, model=invocation.model, thinking_enabled=agent.thinking_enabled,
                                  default_thinking_enabled=agent.default_thinking_enabled,
                                  tools=tuple(agent.tools.values()))
            effective = invocation.expanded_input
    record, images = prepare_user_input(effective, agent.workspace_dir,
        getattr(agent, "_input_permission_engine", None), local_reply=local_reply,
        extra_allowed_directories=getattr(agent, "_input_allowed_directories", ()))
    record["fingerprint"] = value.fingerprint()
    if invocation is not None:
        record["commandInvocation"] = invocation.snapshot()
    prepared = PreparedUserInput(record, images, invocation, original_input=value)
    if local_reply is None:
        prepared.resources = await freeze_mcp_resources(record, images, runtime=agent.project_mcp,
                                                        store=agent.input_resource_store)
    return prepared


def prepare_user_input(
    value: str | UserInput, workspace_dir: str | Path, permission_engine=None,
    *, local_reply: str | None = None, extra_allowed_directories: tuple[str, ...] = (),
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    value = UserInput.text(value) if isinstance(value, str) else value
    if not isinstance(value, UserInput):
        raise TypeError("input must be a string or UserInput")
    if local_reply is not None:
        record, images = prepare_user_input(
            UserInput.text(value.user_text, input_id=value.input_id), workspace_dir,
        )
        record["context"] = deepcopy(value.context)
        record["fingerprint"] = value.fingerprint()
        record["policy"]["local_reply"] = local_reply
        return record, images
    files = normalize_file_inputs(list(value.blocks), workspace_dir, permission_engine,
                                 extra_allowed_directories=extra_allowed_directories)
    if sum(block["type"] == "image" for block in value.blocks) + sum(
        item.get("mimeType", "").startswith("image/") for item in files
    ) > MAX_INPUT_IMAGES:
        raise ValueError("INVALID_INPUT_IMAGE_COUNT")
    images = []
    blocks = []
    for block in value.blocks:
        copied = deepcopy(block)
        if block["type"] == "image":
            try:
                data = base64.b64decode(block["data"], validate=True)
            except ValueError as exc:
                raise ValueError("INVALID_INPUT_IMAGE") from exc
            if not data or len(data) > 20 * 1024 * 1024:
                raise ValueError("INVALID_INPUT_IMAGE_SIZE")
            from .image_store import SessionImageStore
            SessionImageStore._dimensions(data, {"media_type": block["mimeType"]})
            copied = {"type": "image", "mimeType": block["mimeType"],
                      "sha256": sha256(data).hexdigest(), "imageIndex": len(images)}
            images.append({"type": "input_image", "media_type": block["mimeType"], "data": block["data"]})
        blocks.append(copied)
    context = deepcopy(value.context)
    if files:
        context["files"] = files
    image_files = [item for item in files if item.get("mimeType", "").startswith("image/")]
    positions = {item["path"]: len(images) + index for index, item in enumerate(image_files)}
    resource_images = {block["uri"]: positions[str(Path(url2pathname(urlsplit(block["uri"]).path)).resolve())]
                       for block in blocks if block["type"] == "resource_link"
                       and str(Path(url2pathname(urlsplit(block["uri"]).path)).resolve()) in positions}
    return {"schemaVersion": 1, "id": value.input_id or uuid4().hex,
            "fingerprint": value.fingerprint(), "blocks": blocks, "context": context,
            "workspace": str(Path(workspace_dir).resolve()), "policy": {},
            "resourceImages": resource_images}, images


def resource_image_paths(record: dict[str, Any]) -> list[str]:
    return [item["path"] for item in record["context"].get("files", [])
            if item.get("mimeType", "").startswith("image/")]
