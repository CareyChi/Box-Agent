"""生成工作区编辑预览并绑定一次性批准。"""

from __future__ import annotations

import hashlib
from contextvars import ContextVar
from difflib import SequenceMatcher, unified_diff
from itertools import islice
from pathlib import Path
from typing import Any

from ..regular_files import open_regular_file
from .base import ToolResult

_SCOPE = "workspace_edit"
_DIFF_LINE_LIMIT = 400
_approval: ContextVar[tuple[object, str, str] | None] = ContextVar(
    "workspace_edit_approval", default=None,
)


def workspace_edit_diff(path: Path, before: bytes, after: bytes) -> str:
    def lines(data: bytes) -> list[str]:
        parts = data.decode("utf-8", errors="backslashreplace").split("\n")
        return [part + "\n" for part in parts[:-1]] + ([parts[-1]] if parts[-1] else [])

    label = path.as_posix()
    diff = unified_diff(lines(before), lines(after), fromfile=label, tofile=label)
    preview: list[str] = []
    for line in islice(diff, _DIFF_LINE_LIMIT + 1):
        if line.endswith("\r\n"):
            line = line[:-2] + "\n"
        preview.append(line if line.endswith("\n") else line + "\n")
        if not line.endswith("\n"):
            preview.append("\\ No newline at end of file\n")
        if len(preview) > _DIFF_LINE_LIMIT:
            return "".join(preview[:_DIFF_LINE_LIMIT - 1]) + "… diff truncated …\n"
    return "".join(preview)


def workspace_edit_start_line(before: bytes, after: bytes) -> int:
    def lines(data: bytes) -> list[str]:
        parts = data.decode("utf-8", errors="backslashreplace").split("\n")
        return [part + "\n" for part in parts[:-1]] + ([parts[-1]] if parts[-1] else [])

    for tag, _, _, start, _ in SequenceMatcher(None, lines(before), lines(after)).get_opcodes():
        if tag != "equal":
            return start + 1
    return 1


def read_workspace_edit_before(target: Path) -> bytes | None:
    try:
        stream = open_regular_file(target)
    except FileNotFoundError:
        return None
    with stream:
        return stream.read()


class WorkspaceEditConfirmationMixin:
    confirm_workspace_edits = False
    workspace_dir: Path

    def __init__(self) -> None:
        super().__init__()
        self._pending_edit_digests: dict[str, tuple[dict[str, Any], str]] = {}

    def approve_permission_request(self, permission_request: dict[str, Any]) -> None:
        if permission_request.get("scope") == permission_request.get("requested_scope") == _SCOPE:
            path = permission_request["path"]
            pending = self._pending_edit_digests.get(path)
            # 同一路径的新请求可能覆盖旧请求，旧批准不能放行新内容。
            if pending is None or pending[0] is not permission_request:
                return
            del self._pending_edit_digests[path]
            # 批准与引擎重试处于同一个任务，不与其他工具调用共享。
            _approval.set((self, path, pending[1]))

    def _take_pending_edit(self, permission_request: dict[str, Any]) -> str | None:
        if permission_request.get("scope") == permission_request.get("requested_scope") == _SCOPE:
            path = permission_request["path"]
            pending = self._pending_edit_digests.get(path)
            if pending is not None and pending[0] is permission_request:
                del self._pending_edit_digests[path]
                return path
        return None

    def reject_permission_request(self, permission_request: dict[str, Any]) -> None:
        self._take_pending_edit(permission_request)

    def _workspace_edit_path(self, target: Path, *, replace: bool = False) -> Path | None:
        if not self.confirm_workspace_edits:
            return None
        resolved = target.parent.resolve() / target.name if replace else target.resolve()
        if resolved.is_relative_to(self.workspace_dir.resolve()):
            return resolved
        return None

    def _confirm_workspace_edit(
        self, target: Path, before: bytes | None, after: bytes,
    ) -> ToolResult | None:
        path = str(target)
        operation = "create" if before is None else "edit"
        digest = hashlib.sha256(operation.encode("ascii"))
        digest.update(hashlib.sha256(before or b"").digest())
        digest.update(after)
        key = (self, path, digest.hexdigest())
        approval = _approval.get()
        if approval is not None and approval[0] is self:
            _approval.set(None)
            if approval == key:
                return None

        result = ToolResult(
            success=False,
            permission_request={
                "scope": _SCOPE,
                "requested_scope": _SCOPE,
                "operation": operation,
                "path": path,
                "diff": workspace_edit_diff(
                    target.relative_to(self.workspace_dir.resolve()),
                    before or b"",
                    after,
                ),
                "reason": "Workspace file write requires confirmation.",
                "temporary_supported": True,
                "persistent_supported": False,
            },
        )
        self._pending_edit_digests[path] = (result.permission_request, key[2])
        return result
