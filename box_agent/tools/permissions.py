"""Capability-based permission engine.

Phase 1 capabilities:
- filesystem.read  — read file/directory
- filesystem.write — write/edit/delete file
- memory.openclaw_import — import memory from OpenClaw

PermissionDecision = PermissionEngine(CapabilityPolicy).check(capability, resource)

permission_request payload format (canonical, matches box-agent-permissions.md):
{
    "type": "permission_request",
    "scope": "filesystem",          # capability namespace
    "requested_scope": "user_home", # scope being requested
    "path": "/Users/.../file",      # flat path field (filesystem only)
    "reason": "...",
    "temporary_supported": true,
    "persistent_supported": true
}
"""

from __future__ import annotations

import hashlib
import logging
import os
import posixpath
import re
import stat
import sys
from collections.abc import Awaitable, Callable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, field_validator

from box_agent.user_paths import state_path
from box_agent.resource_paths import bundled_resource_dir
from .safety import _SED_SUBST_RE as _SAFETY_SED_SUBST_RE
from .safety import builtin_skill_write_error, inspect_shell_path_arguments
from .shell_inspection import (
    ShellInvocation,
    UNRESOLVED_DIRECTORY,
    _WINDOWS_ENV_RE,
    _shell_script_indices,
    _split_shell_segments,
    expand_windows_operand,
    inspect_shell_command,
    mask_data_heredoc_bodies,
    mask_openssl_subject_args,
    mask_readonly_awk_programs,
    mask_readonly_sed_programs,
    shell_home,
)
from .python_shell_inspection import mask_python_non_path_literals, python_source_argument_index

if TYPE_CHECKING:
    from box_agent.config import Config

log = logging.getLogger(__name__)

# Phase 1 capability constants
FILESYSTEM_READ = "filesystem.read"
FILESYSTEM_WRITE = "filesystem.write"
MEMORY_OPENCLAW_IMPORT = "memory.openclaw_import"


@dataclass(frozen=True)
class InvocationPermissionGrant:
    scope: str
    requested_scope: str
    path: Path | None = None
    operation: str = ""


_invocation_grants: ContextVar[tuple[InvocationPermissionGrant, ...]] = ContextVar(
    "invocation_permission_grants", default=(),
)


def permission_request_grant(request: Mapping[str, object]) -> InvocationPermissionGrant | None:
    """Capture the requested target before awaiting its host decision."""
    scope = str(request.get("scope") or "")
    requested_scope = str(request.get("requested_scope") or "")
    if not scope or not requested_scope:
        return None
    if scope == "filesystem":
        operation = request.get("operation")
        path = request.get("path")
        if operation not in {"read", "write"} or not isinstance(path, str) or not path:
            return None
        return InvocationPermissionGrant(scope, requested_scope, Path(path).expanduser().resolve(), operation)
    return InvocationPermissionGrant(scope, requested_scope)


@contextmanager
def bind_invocation_permission_grants(grants: tuple[InvocationPermissionGrant, ...]):
    token = _invocation_grants.set(grants)
    try:
        yield
    finally:
        _invocation_grants.reset(token)


def _invocation_permission_granted(scope: str, requested_scope: str = "", *,
                                   path: Path | None = None, operation: str = "") -> bool:
    return any(grant.scope == scope and (
        grant.path == path and grant.operation == operation if scope == "filesystem"
        else grant.requested_scope == requested_scope
    ) for grant in _invocation_grants.get())


@dataclass(frozen=True)
class _ManagedSoffice:
    root: Path
    root_target: Path
    executable: Path
    target: Path
    identity: tuple[int, int, int, int, int]
    digest: bytes


def _file_identity(value: os.stat_result) -> tuple[int, int, int, int, int]:
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns


def _executable_identity(path: Path, expected_size: int) -> tuple[tuple[int, int, int, int, int], bytes]:
    """Fingerprint a stable regular file without following a replacement link."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as source:
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size != expected_size:
            raise ValueError("Managed executable changed while being checked")
        digest = hashlib.sha256()
        remaining = before.st_size
        while remaining:
            chunk = source.read(min(remaining, 65536))
            if not chunk:
                raise ValueError("Managed executable changed while being checked")
            digest.update(chunk)
            remaining -= len(chunk)
        identity = _file_identity(before)
        if identity != _file_identity(os.fstat(source.fileno())) or identity != _file_identity(path.stat()):
            raise ValueError("Managed executable changed while being checked")
        return identity, digest.digest()


def _managed_soffice_from_environment(home: Path) -> _ManagedSoffice | None:
    """Capture only the host's managed LibreOffice executable, never a directory grant."""
    raw_root = os.environ.get("BOX_AGENT_RENDER_RUNTIME")
    raw_executable = os.environ.get("BOX_AGENT_SOFFICE")
    if not raw_root or not raw_executable:
        return None
    try:
        root, executable = Path(raw_root), Path(raw_executable)
        if not root.is_absolute() or not executable.is_absolute():
            return None
        root = Path(os.path.abspath(root))
        executable = Path(os.path.abspath(executable))
        root_target, target = root.resolve(strict=True), executable.resolve(strict=True)
        if (
            not root_target.is_dir()
            or home.is_relative_to(root_target)
            or root_target == root_target.parent
            or not executable.is_relative_to(root)
            or not target.is_relative_to(root_target)
        ):
            return None
        metadata = target.stat()
        if not stat.S_ISREG(metadata.st_mode) or not os.access(executable, os.X_OK):
            return None
        identity, digest = _executable_identity(target, metadata.st_size)
        return _ManagedSoffice(root, root_target, executable, target, identity, digest)
    except (OSError, RuntimeError, ValueError):
        return None


class CapabilityPolicy(BaseModel):
    """Immutable capability policy. Constructed once, never mutated.

    Canonical config field is a single ``filesystem_scope`` (maps to
    ``officev3.permissions.filesystem.scope``). Read and write share the same
    scope — no read/write split in the protocol.

    ``allowed_directories`` is an additive whitelist layered on top of the
    selected base scope.
    """

    filesystem_scope: str = "session_workspace"
    allowed_directories: tuple[str, ...] = ()
    openclaw_import_enabled: bool = True
    session_workspace_root: str = ""
    # Internal source identity, derived from tools.skills_dir, never a host permission override.
    builtin_skills_dir: Path | None = None

    @classmethod
    def from_config(cls, config: Config) -> CapabilityPolicy:
        from box_agent.skill_paths import managed_builtin_skills_dir

        o = config.officev3
        builtin = managed_builtin_skills_dir(config)
        return cls(
            filesystem_scope=o.permissions.filesystem.scope,
            allowed_directories=tuple(o.permissions.filesystem.allowed_directories),
            openclaw_import_enabled=o.permissions.memory.openclaw_import,
            session_workspace_root=o.paths.session_workspace_root,
            builtin_skills_dir=builtin,
        )

    def with_overrides(self, overrides: dict) -> CapabilityPolicy:
        """Produce a new CapabilityPolicy by applying session-level overrides.

        Canonical override key is ``filesystem.scope``.
        Never mutates self. Returns a new instance.
        """
        updates: dict = {}
        fs = overrides.get("filesystem", {})
        if isinstance(fs, dict) and "scope" in fs:
            updates["filesystem_scope"] = fs["scope"]

        mem = overrides.get("memory", {})
        if isinstance(mem, dict) and "openclaw_import" in mem:
            updates["openclaw_import_enabled"] = mem["openclaw_import"]

        if not updates:
            return self
        return self.model_copy(update=updates)

    def with_filesystem_overrides(
        self,
        session_workspace_root: str | None = None,
        allowed_directories: tuple[str, ...] | list[str] | None = None,
        filesystem_scope: str | None = None,
        replace_allowed_directories: bool = False,
    ) -> CapabilityPolicy:
        """Apply per-session filesystem context from a trusted host.

        Unlike ``with_overrides`` this is intended for the host (e.g. an ACP
        client like office-raccoon) to declare *where* the session lives —
        the workspace root and additional whitelisted directories — rather
        than for runtime escalation. Escalation should still go through
        in-band ``permission/request`` negotiation.

        Any field left as ``None`` is left unchanged.
        """
        updates: dict = {}
        if session_workspace_root is not None:
            updates["session_workspace_root"] = session_workspace_root
        if allowed_directories is not None:
            if replace_allowed_directories:
                updates["allowed_directories"] = tuple(dict.fromkeys(allowed_directories))
            else:
                # Legacy host context remains additive for clients that have
                # not opted into the session permission protocol.
                merged = list(self.allowed_directories) + [
                    d for d in allowed_directories if d not in self.allowed_directories
                ]
                updates["allowed_directories"] = tuple(merged)
        if filesystem_scope is not None:
            updates["filesystem_scope"] = filesystem_scope
        if not updates:
            return self
        return self.model_copy(update=updates)


class PermissionDecision(BaseModel):
    """Result of a permission check."""

    allowed: bool
    reason: str | None = None
    feedback: str | None = None
    permission_request: dict | None = None  # None means "denied without escalation option"

    @field_validator("feedback")
    @classmethod
    def normalize_feedback(cls, value: str | None) -> str | None:
        return value if value and value.strip() else None


class PermissionEngine:
    """Capability-based permission enforcement.

    Takes a frozen CapabilityPolicy and a workspace_dir. Policy is never
    mutated in place; verified executable metadata is cached separately.
    """

    def __init__(
        self,
        policy: CapabilityPolicy,
        workspace_dir: Path,
        grant_store: GrantStore | None = None,
    ):
        self._policy = policy
        self._workspace_dir = workspace_dir.resolve()
        self._grant_store = grant_store
        if policy.session_workspace_root:
            self._session_workspace_root = Path(policy.session_workspace_root).expanduser().resolve()
        else:
            log.warning(
                "permission/no_session_workspace_root: "
                "officev3.paths.session_workspace_root is not set; "
                "falling back to workspace_dir=%s for session_workspace scope. "
                "officev3 should always write this field.",
                workspace_dir,
            )
            self._session_workspace_root = self._workspace_dir
        self._home_dir = Path.home().resolve()
        # Pre-resolve the allow-list once. Skip entries that fail to resolve
        # (e.g. the user typed garbage into config) so a single bad entry
        # doesn't disable the whole engine.
        resolved_dirs: list[Path] = []
        for d in policy.allowed_directories:
            try:
                resolved_dirs.append(Path(d).expanduser().resolve())
            except (OSError, RuntimeError) as exc:
                log.warning("permission/bad_allowed_dir", extra={"path": d, "error": str(exc)})
        self._allowed_dirs: tuple[Path, ...] = tuple(resolved_dirs)

        # Product directories belong to this process and its launching host.
        package_root = Path(__file__).resolve().parents[1]
        product_roots = [package_root]
        try:
            product_roots.append(state_path("", home_dir=self._home_dir).resolve())
        except (OSError, RuntimeError):
            pass
        if getattr(sys, "frozen", False):
            entry_dir = Path(sys.executable).resolve().parent
            runtime_root = entry_dir.parent
            if entry_dir.name == "bin" and (runtime_root / "manifest.json").is_file():
                product_roots.append(runtime_root)
        for name in ("BOX_AGENT_RUNTIME_ROOT", "BOX_AGENT_CLIENT_ROOT", "BOX_AGENT_CLIENT_DATA_ROOT"):
            raw = os.environ.get(name)
            if raw and Path(raw).is_absolute():
                product_roots.append(Path(raw))
        self._product_dirs = self._resolve_product_dirs(product_roots)
        self._managed_soffice = _managed_soffice_from_environment(self._home_dir)
        self._managed_soffice_verified_identity = (
            self._managed_soffice.identity if self._managed_soffice else None
        )

        # Built-in Skill write protection takes precedence over product
        # directory grants, using the canonical root and requested target.
        try:
            self._builtin_skills_dir: Path | None = (
                Path(policy.builtin_skills_dir) if policy.builtin_skills_dir
                else bundled_resource_dir("skills", package_dir=package_root)
            ).resolve()
        except (OSError, RuntimeError):
            self._builtin_skills_dir = None

        app_candidates = [
            "/Applications",
            "/System/Applications",
            "/usr/bin",
            "/usr/local/bin",
            "/opt",
            "/snap/bin",
        ]
        for env_name in ("ProgramFiles", "ProgramFiles(x86)"):
            if value := os.environ.get(env_name):
                app_candidates.append(value)
        resolved_app_dirs: list[Path] = []
        for d in app_candidates:
            try:
                resolved = Path(d).expanduser().resolve()
            except (OSError, RuntimeError):
                continue
            if resolved not in resolved_app_dirs:
                resolved_app_dirs.append(resolved)
        self._app_read_dirs: tuple[Path, ...] = tuple(resolved_app_dirs)

    def _resolve_product_dirs(self, roots: list[Path]) -> tuple[Path, ...]:
        resolved_dirs = []
        for path in roots:
            try:
                root = path.resolve()
                if self._home_dir.is_relative_to(root) or root == root.parent:
                    continue
            except (OSError, RuntimeError, ValueError):
                continue
            if root not in resolved_dirs:
                resolved_dirs.append(root)
        return tuple(resolved_dirs)

    def _is_bash_product_path(self, path: Path) -> bool:
        # Normalize lexical traversal before identifying the trusted product
        # root. Resolve ancestors to support a symlinked runtime/client entry,
        # while allowing links below that entry to lead outside its real tree.
        candidate = Path(os.path.abspath(path.expanduser()))
        for ancestor in (candidate, *candidate.parents):
            try:
                resolved = ancestor.resolve(strict=False)
            except (OSError, RuntimeError, ValueError):
                continue
            if any(self._is_inside(resolved, root) for root in self._product_dirs):
                return True
        return False

    def _is_managed_soffice_read(self, path: Path, resolved: Path) -> bool:
        runtime = self._managed_soffice
        if runtime is None:
            return False
        try:
            # A same-package repair can replace the file at the same path.
            # Accept only the original trusted bytes, never a new target/content.
            matches_path = (
                Path(os.path.abspath(path)) == runtime.executable
                and resolved == runtime.target
                and runtime.root.resolve(strict=True) == runtime.root_target
                and runtime.executable.resolve(strict=True) == runtime.target
                and os.access(runtime.executable, os.X_OK)
            )
            if not matches_path:
                return False
            current = runtime.target.stat()
            if not stat.S_ISREG(current.st_mode):
                return False
            if _file_identity(current) == self._managed_soffice_verified_identity:
                return True
            identity, digest = _executable_identity(runtime.target, runtime.identity[2])
            if digest != runtime.digest:
                return False
            # Keep the original trusted digest while remembering an identical
            # replacement, so later calls do not hash the same bytes again.
            self._managed_soffice_verified_identity = identity
            return True
        except (OSError, RuntimeError, ValueError):
            return False

    @property
    def policy(self) -> CapabilityPolicy:
        return self._policy

    def check(
        self,
        capability: str,
        resource: dict,
        tool_name: str | None = None,
    ) -> PermissionDecision:
        if capability == FILESYSTEM_READ:
            return self._check_filesystem(
                Path(resource["path"]),
                self._policy.filesystem_scope,
                "read",
                tool_name,
            )
        elif capability == FILESYSTEM_WRITE:
            return self._check_filesystem(
                Path(resource["path"]),
                self._policy.filesystem_scope,
                "write",
                tool_name,
            )
        elif capability == MEMORY_OPENCLAW_IMPORT:
            return self._check_memory_openclaw()
        return PermissionDecision(
            allowed=False, reason=f"Unknown capability: {capability}"
        )

    # ── filesystem ──

    def _check_filesystem(
        self, path: Path, scope: str, operation: str, tool_name: str | None = None
    ) -> PermissionDecision:
        try:
            # Resolve through missing targets as well, including dangling links
            # and ".." after a directory the command has yet to create.
            resolved = path.expanduser().resolve(strict=False)
        except (OSError, RuntimeError, ValueError):
            return PermissionDecision(allowed=False, reason=f"Access denied: cannot resolve {path}")

        from ..mcp_input_resources import input_resource_access
        resource_access = input_resource_access(resolved, operation)
        if resource_access is not None:
            return PermissionDecision(allowed=resource_access,
                reason=None if resource_access else "MCP_RESOURCE_READ_ONLY: only verified attached resource files may be read")

        if operation == "write":
            from .control_paths import control_write_error
            if error := control_write_error(path):
                return PermissionDecision(allowed=False, reason=error)

        if self._grant_store is not None:
            resource_decision = self._grant_store.input_resource_access(resolved, operation)
            if resource_decision is not None:
                return PermissionDecision(allowed=resource_decision,
                    reason=None if resource_decision else "MCP_RESOURCE_READ_ONLY: only verified attached resource files may be read")

        if operation == "write" and self._builtin_skills_dir:
            if error := builtin_skill_write_error(resolved, self._builtin_skills_dir):
                return PermissionDecision(allowed=False, reason=error)

        if (
            operation == "read"
            and tool_name == "bash"
            and self._is_managed_soffice_read(path, resolved)
        ):
            return PermissionDecision(allowed=True)

        if tool_name == "bash" and self._is_bash_product_path(path):
            return PermissionDecision(allowed=True)

        if _invocation_permission_granted("filesystem", path=resolved, operation=operation):
            return PermissionDecision(allowed=True)

        # Explicit host directory grants retain their configured lifetime.
        if self._grant_store and self._grant_store.has_filesystem_dir_grant(resolved):
            return PermissionDecision(allowed=True)

        # Legacy elevation: an ACP caller (or a test) may still record a
        # broad ("filesystem", "user_home") grant via add_grant(). Honor it
        # by elevating the working scope for this check only.
        if self._grant_store and scope == "session_workspace":
            if self._grant_store.has_grant("filesystem", "user_home"):
                scope = "user_home"

        if self._path_allowed_by_scope(resolved, scope, operation, tool_name):
            return PermissionDecision(allowed=True)

        escalation = self._compute_escalation(resolved, scope, requested_path=path)

        if escalation is None:
            log.warning(
                "permission/denied path=%s resolved=%s scope=%s op=%s reason=no-escalation",
                path, resolved, scope, operation,
                extra={"permission_diagnostic": True},
            )
            return PermissionDecision(
                allowed=False,
                reason=(
                    f"Access denied: {operation} to {path} (resolved: {resolved}) "
                    f"is outside all allowed scopes (active scope: {scope})."
                ),
            )

        log.warning(
            "permission/denied path=%s resolved=%s scope=%s op=%s escalation=%s",
            path, resolved, scope, operation, escalation,
            extra={"permission_diagnostic": True},
        )
        return PermissionDecision(
            allowed=False,
            reason=f"Access denied: {operation} to {path} is outside {scope}.",
            permission_request={
                "type": "permission_request",
                "scope": "filesystem",
                "requested_scope": escalation,
                "path": str(path),
                "operation": operation,
                "reason": f"Path is outside {scope}",
                "temporary_supported": True,
                "persistent_supported": True,
                "persistent_label": "始终允许此目录",
            },
        )

    def _compute_escalation(
        self,
        resolved: Path,
        current_scope: str,
        *,
        requested_path: Path,
    ) -> str | None:
        """Return the host protocol escalation for an out-of-scope path.

        Existing home-directory escalation semantics remain unchanged.
        officev3 also persists explicit Windows drive/UNC approvals as
        path-specific custom directories. The host protocol currently uses
        ``requested_scope=user_home`` as the filesystem approval discriminator
        even when the approved grant is a narrower directory outside home.
        """
        if current_scope not in ("session_workspace", "custom", "user_home"):
            return None
        if current_scope in ("session_workspace", "custom"):
            if self._is_under_home(resolved):
                return "user_home"
        raw = str(requested_path)
        explicit_windows_path = bool(re.match(r"^(?:[A-Za-z]:[\\/]|\\\\)", raw))
        if explicit_windows_path:
            return "user_home"
        return None

    def _is_inside(self, target: Path, root: Path) -> bool:
        """True if ``target`` equals or is contained within ``root``.

        Both paths must already be resolved. Uses ``Path.relative_to`` for
        component-wise containment so ``/Users/x/Download`` does not match
        ``/Users/x/Downloads`` (the bug spec section 6 calls out).
        """
        try:
            target.relative_to(root)
            return True
        except ValueError:
            return False

    def _is_under_home(self, resolved: Path) -> bool:
        return self._is_inside(resolved, self._home_dir)

    def _path_allowed_by_scope(
        self, resolved: Path, scope: str, operation: str, tool_name: str | None = None
    ) -> bool:
        # workspace_dir is always allowed regardless of scope
        if self._is_inside(resolved, self._workspace_dir):
            return True

        if any(self._is_inside(resolved, root) for root in self._product_dirs):
            return True

        # Packaged built-in skills are executable product resources rather
        # than user data. Bash may read them, but never write them.
        if (
            operation == "read"
            and self._builtin_skills_dir is not None
            and self._is_inside(resolved, self._builtin_skills_dir)
        ):
            return True

        # Only direct children of OS temp roots are legacy scratch files.
        # A matching filename inside a user/test directory grants no access.
        if resolved.name.startswith("box_agent_"):
            for temp_dir in (Path("/tmp"), Path("/var/tmp")):
                try:
                    if resolved.parent == temp_dir.resolve():
                        return True
                except (OSError, RuntimeError):
                    continue

        # Read-only access to common application / executable install roots is
        # allowed so tools can probe or run dependencies such as LibreOffice
        # without requiring broad user-home access. Bash command paths stay
        # gated so absolute binaries like /bin/echo do not bypass negotiation.
        # Writes remain blocked.
        if operation == "read" and tool_name != "bash":
            for app_dir in self._app_read_dirs:
                if self._is_inside(resolved, app_dir):
                    return True

        if scope == "user_home":
            if self._is_under_home(resolved):
                return True
            return any(self._is_inside(resolved, allowed) for allowed in self._allowed_dirs)

        # session_workspace and custom share the same semantics:
        # session_workspace_root + workspace_dir + allowed_directories.
        if scope in ("session_workspace", "custom"):
            if self._is_inside(resolved, self._session_workspace_root):
                return True
            return any(self._is_inside(resolved, allowed) for allowed in self._allowed_dirs)

        # Unknown scope — fail closed.
        log.warning("permission/unknown_scope", extra={"scope": scope})
        return False

    # ── memory ──

    def _check_memory_openclaw(self) -> PermissionDecision:
        if self._policy.openclaw_import_enabled:
            return PermissionDecision(allowed=True)
        if _invocation_permission_granted("memory", "openclaw_import"):
            return PermissionDecision(allowed=True)
        if self._grant_store and self._grant_store.has_grant("memory", "openclaw_import"):
            return PermissionDecision(allowed=True)
        return PermissionDecision(
            allowed=False,
            reason="OpenClaw memory import is disabled by officev3 policy.",
            permission_request={
                "type": "permission_request",
                "scope": "memory",
                "requested_scope": "openclaw_import",
                "reason": "OpenClaw memory import is disabled",
                "temporary_supported": True,
                "persistent_supported": True,
            },
        )

class GrantStore:
    """Tracks in-band permission grants at prompt and session scope.

    Two grant tables coexist:

    * Capability grants — keyed by ``(scope, requested_scope)`` tuples, e.g.
      ``("memory", "openclaw_import")``. Used for non-filesystem capabilities
      (and as a legacy back-compat path for ``("filesystem", "user_home")``).
    * Filesystem directory grants — resolved ``Path`` objects, recorded for
      explicit session approval or by the host's grant APIs.

    Explicit host prompt grants are cleared between prompts. Ordinary one-call
    decisions live only in the invocation continuation; session grants persist
    for the session lifetime.
    """

    def __init__(self) -> None:
        self._session_grants: set[tuple[str, str]] = set()
        self._prompt_grants: set[tuple[str, str]] = set()
        self._session_dirs: set[Path] = set()
        # 单独发布本机来源，删除或重载它不影响独立的会话授权。
        self._project_dirs: frozenset[Path] = frozenset()
        self.save_project_directory: Callable[[Path], Awaitable[None]] | None = None
        self._prompt_dirs: set[Path] = set()
        self._input_resource_roots: set[Path] = set()
        self._input_resources: dict[Path, str] = {}

    def register_input_resource_root(self, directory: Path) -> None:
        self._input_resource_roots.add(directory.resolve())

    def register_input_resource(self, path: Path, digest: str) -> None:
        self._input_resources[path.resolve()] = digest

    def input_resource_access(self, target: Path, operation: str) -> bool | None:
        if operation == "write" and any(root.is_relative_to(target) for root in self._input_resource_roots):
            return False
        if not any(target == root or target.is_relative_to(root) for root in tuple(self._input_resource_roots)):
            return None
        digest = self._input_resources.get(target)
        if operation != "read" or digest is None:
            return False
        try:
            import hashlib
            fd = os.open(target, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > 8 * 1024 * 1024 or info.st_nlink != 1:
                    return False
                result = hashlib.sha256()
                data = stream.read(8 * 1024 * 1024 + 1)
                if len(data) != info.st_size:
                    return False
                result.update(data)
            return result.hexdigest() == digest
        except OSError:
            return False

    # ── capability-style grants ──

    @property
    def has_session_grants(self) -> bool:
        return bool(self._session_grants or self._session_dirs or self._project_dirs)

    def has_grant(self, scope: str, requested_scope: str) -> bool:
        key = (scope, requested_scope)
        return key in self._session_grants or key in self._prompt_grants

    def add_grant(self, scope: str, requested_scope: str, grant_scope: str) -> None:
        """Record a grant.  *grant_scope* is ``"prompt"`` or ``"session"``."""
        key = (scope, requested_scope)
        if grant_scope == "session":
            self._session_grants.add(key)
        else:
            self._prompt_grants.add(key)

    # ── filesystem directory grants ──

    def add_filesystem_dir_grant(self, directory: Path, grant_scope: str) -> None:
        """Allow reads/writes under ``directory`` for the lifetime of *grant_scope*.

        ``directory`` is resolved before storage so equality / containment
        checks are stable against symlinks and ``..`` segments.
        """
        resolved = directory.expanduser().resolve()
        if grant_scope == "session":
            self._session_dirs.add(resolved)
        else:
            self._prompt_dirs.add(resolved)

    def publish_project_directories(self, directories: frozenset[Path]) -> None:
        """仅接受宿主已验证并批准的规范目录快照。"""
        self._project_dirs = directories

    def has_filesystem_dir_grant(self, target: Path) -> bool:
        """True if any granted dir equals or contains *target*.

        ``target`` should already be resolved by the caller (the engine does
        this before querying the grant store).
        """
        # Checks may run in a disk worker while the session records a grant.
        # Iterate snapshots rather than live sets that another thread mutates.
        for d in (*self._session_dirs, *self._project_dirs):
            if target == d:
                return True
            try:
                target.relative_to(d)
                return True
            except ValueError:
                pass
        for d in tuple(self._prompt_dirs):
            if target == d:
                return True
            try:
                target.relative_to(d)
                return True
            except ValueError:
                pass
        return False

    def clear_prompt_grants(self) -> None:
        """Called at the start of each prompt to reset prompt-level grants."""
        self._prompt_grants.clear()
        self._prompt_dirs.clear()

    def apply_permission_grant(
        self, request: Mapping[str, object], grant_scope: str,
    ) -> bool:
        """Validate one-call decisions or record an explicit session grant."""
        if grant_scope not in {"prompt", "session"}:
            return False
        support_key = "temporary_supported" if grant_scope == "prompt" else "persistent_supported"
        if request.get(support_key, True) is False:
            return False
        scope = str(request.get("scope") or "")
        requested_scope = str(request.get("requested_scope") or "")
        if scope in {"safety", "tool_rule"}:
            # Dangerous-command approval is consumed once by the tool retry.
            return True
        path = str(request.get("path") or "")
        if scope == "filesystem" and path:
            try:
                resolved = Path(path).expanduser().resolve()
                if grant_scope == "session":
                    directory = resolved if resolved.is_dir() else resolved.parent
                    self.add_filesystem_dir_grant(directory, grant_scope)
            except (OSError, RuntimeError, ValueError):
                return False
            return True
        if not scope or not requested_scope:
            return False
        if grant_scope == "session":
            self.add_grant(scope, requested_scope, grant_scope)
        return True


# ── Bash helper ──


# Absolute paths: a leading '/' followed by chars that are plausibly part of a
# real filesystem path. We exclude shell/regex metacharacters (`<>$(){};|&`) so
# that fragments embedded in `sed`/HTML/redirects do not get mis-extracted as
# paths (e.g. `/<strong>$1<\/strong>/g`). Backslash is also excluded except
# for a shell-escaped space (`Application\ Support`), which stays part of the
# path and is unescaped after matching.
#
# Prefix `["\']` may anchor a path (e.g. `cp "/tmp/a"`), but only when it is
# an *opening* quote — a closing quote after `"$VAR"` / `"${VAR}"` followed by
# `/slide-*.png` would otherwise produce a phantom `/slide-*.png` absolute
# path. The negative lookbehind `(?<![\w}])` enforces that the quote is not
# preceded by a word char or `}` (variable close).
_ABS_PATH_RE = re.compile(r'(?:^|\s|(?<![\w}])["\'])(\/(?:[^\s"\'\\<>$(){};|&]|\\ )+)')
_TILDE_PATH_RE = re.compile(r'(?:^|\s|["\';=])(~(?!\\)(?:/[^\s"\'\\;|&]*)?)')
_HOME_VAR_RE = re.compile(r'\$(?:HOME\b|\{HOME\})((?:/[^\s"\'\\;|&]*)?)')
_WIN_TILDE_PATH_RE = re.compile(r'(?:^|\s|["\';=])(~(?:[\\/][^\s"\'<>;|&]*)?)')
_WIN_HOME_VAR_RE = re.compile(r'\$(?:HOME\b|\{HOME\})((?:[\\/][^\s"\'<>;|&]*)?)')
_WIN_ENV_PATH_RE = re.compile(
    rf'(?:{_WINDOWS_ENV_RE.pattern})(?:[\\/][^\s"\'<>;|&]*)?', re.IGNORECASE,
)
_SHELL_PATH_ASSIGNMENT_RE = re.compile(
    r"(?m)(?:^|[;\n]\s*)(?:export\s+)?"
    r"([A-Za-z_][A-Za-z0-9_]*)="
    r"(?:\"([^\"]*)\"|'([^']*)'|([^\s;]+))"
)

# Real shell redirect operators (`>`, `>>`, `2>`, `2>>`, ...). When followed by
# a path, that path is what we want to extract — but we must distinguish a real
# redirect from a `>` that happens to be the closing bracket of an HTML/XML
# tag (e.g. `</strong>/g`). A redirect is preceded by whitespace, start-of-
# string, or an fd digit. We rewrite those to whitespace before extraction so
# the existing whitespace-prefix path regex picks the target up cleanly.
_REDIRECT_RE = re.compile(r'(^|[\s\d])>{1,2}')

# Balanced quoted segments: `"..."` or `'...'`. Used by the quote-aware
# pre-pass so paths containing spaces (e.g. `"/Users/me/Box 工作区/x"`,
# `"C:\Users\foo bar\x"`) get extracted as a single token instead of being
# truncated at the first space by `_ABS_PATH_RE`'s whitespace-bounded char
# class. Non-greedy and matches `"` / `'` symmetrically.
_QUOTED_SEGMENT_RE = re.compile(r'(["\'])([^"\']*?)\1')
_QUOTED_ABSOLUTE_SUFFIX_RE = re.compile(
    r'(["\'])((?:/[^"\']*|\$(?:HOME|\{HOME\})(?:/[^"\']*)?))\1(/[^\s"\'<>;|&]*)'
)

# Windows-style absolute path: drive letter + `:` + `\` or `/`.
_WIN_DRIVE_RE = re.compile(r'^[A-Za-z]:[\\/]')

# Unquoted Windows drive paths: `C:\foo\bar` or `D:/foo/bar`. Must be a single
# letter (so `https:` / `file:` URL schemes are not mistaken for drives) at a
# non-word boundary. The wider boundary also supports cmd's escaped quotes
# (`\"D:\path\"`). Stops at whitespace, shell metachars, or quotes; backslash
# IS kept (it's a path separator on Windows, not a shell escape inside an
# unquoted path on cmd/PowerShell). Regular quoted Windows drive paths are
# already handled by the `_QUOTED_SEGMENT_RE` pre-pass.
_WIN_DRIVE_PATH_RE = re.compile(
    r'(?<![A-Za-z0-9])([A-Za-z]:[\\/][^\s"\'<>;|&]*)'
)

# ``cmd.exe`` and its built-ins use slash-prefixed switches (``/d``, ``/c``,
# ``exit /b``). They look like short POSIX absolute paths to
# ``_ABS_PATH_RE`` even though they are command syntax, not filesystem
# resources. Only suppress these ambiguous one-letter tokens when the command
# explicitly invokes the Windows command processor; ``/d`` remains a valid
# path for ordinary POSIX shell commands.
_WINDOWS_CMD_INVOKE_RE = re.compile(
    r'(?:^|[\s;&|])cmd(?:\.exe)?(?=\s|$)',
    re.IGNORECASE,
)
_WINDOWS_CMD_SWITCH_RE = re.compile(
    r'(?<!\S)/(?:[a-z?](?::(?:on|off))?)(?=\s|["\');&|]|$)',
    re.IGNORECASE,
)
_WINDOWS_CMD_PAYLOAD_RE = re.compile(
    r"""[ \t]*cmd(?:\.exe)?(?:[ \t]+/(?:[dqsau]|[efv]:(?:on|off)))*[ \t]+/[ck][ \t]+""",
    re.IGNORECASE,
)

# ``exit /b`` is valid cmd syntax even when the command string is passed
# directly instead of being wrapped in ``cmd.exe /c``. In that form the
# general cmd-wrapper check above cannot identify the dialect, but ``/b`` is
# still unambiguously an option to the ``exit`` builtin rather than a path.
_WINDOWS_EXIT_SWITCH_RE = re.compile(
    r'(?P<prefix>(?:^|[\s;&|])exit\s+)/b(?=\s|["\');&|]|$)',
    re.IGNORECASE,
)


def _mask_windows_cmd_switches(command: str) -> str:
    masked = _WINDOWS_EXIT_SWITCH_RE.sub(r'\g<prefix> ', command)
    if _WINDOWS_CMD_INVOKE_RE.search(command):
        masked = _WINDOWS_CMD_SWITCH_RE.sub(" ", masked)
    return masked


def prepare_shell_path_command(command: str, *, posix: bool, dequote: bool = True) -> tuple[str, bool]:
    # 只在实际分段的命令位置剥去 cmd 外壳。引号中的普通文本不影响方言。
    if not _WINDOWS_CMD_PAYLOAD_RE.search(command):
        return command, posix
    parts: list[str] = []
    cursor = 0
    for segment, start, _ in _split_shell_segments(command)[0]:
        if not (match := _WINDOWS_CMD_PAYLOAD_RE.match(segment)):
            continue
        body = segment[match.end():].strip()
        if len(body) >= 2 and body[0] == body[-1] and body[0] in "'\"":
            body = body[1:-1]
            if dequote:
                body = body.replace(r'\"', '"')
        parts.extend((command[cursor:start], body))
        cursor = start + len(segment)
    if not parts:
        return command, posix
    parts.append(command[cursor:])
    return _WINDOWS_CMD_SWITCH_RE.sub(" ", "".join(parts)), False


def expand_inline_shell_path_variables(
    command: str,
    *,
    environment: Mapping[str, str] | None = None,
    posix: bool = True,
) -> str:
    """Expand absolute path variables declared inside one shell command.

    This is intentionally narrower than shell evaluation: only variables
    assigned in the command itself and resolving to absolute filesystem paths
    are substituted. It lets permission analysis understand common Skill
    commands such as ``OUT=/abs/path; mkdir -p "$OUT/assets"`` without reading
    ambient environment values or executing shell code.
    """

    path_vars: dict[str, str] = {}
    if environment is not None:
        scratch_dir = environment.get("BOX_AGENT_SCRATCH_DIR")
        if isinstance(scratch_dir, str) and scratch_dir.strip() and (
            os.path.isabs(scratch_dir) or posixpath.isabs(scratch_dir) or _WIN_DRIVE_RE.match(scratch_dir)
        ):
            path_vars["BOX_AGENT_SCRATCH_DIR"] = scratch_dir
    home = shell_home(environment, posix=posix)

    def substitute_known(value: str) -> str:
        for name, resolved in path_vars.items():
            value = re.sub(
                rf"\$\{{{re.escape(name)}\}}|\${re.escape(name)}\b",
                lambda _m, r=resolved: r,
                value,
            )
        return value

    for match in _SHELL_PATH_ASSIGNMENT_RE.finditer(command):
        name = match.group(1)
        raw_value = next(
            (value for value in match.groups()[1:] if value is not None),
            "",
        )
        expanded = substitute_known(raw_value)
        if expanded == "~" or expanded.startswith("~/") or (not posix and expanded.startswith("~\\")):
            expanded = home + expanded[1:]
        elif not expanded.startswith("~\\"):
            expanded = os.path.expanduser(expanded)
        if expanded in ("$HOME", "${HOME}"):
            expanded = home
        elif expanded.startswith("$HOME/"):
            expanded = home + expanded[5:]
        elif expanded.startswith("${HOME}/"):
            expanded = home + expanded[7:]
        if os.path.isabs(expanded) or posixpath.isabs(expanded) or _WIN_DRIVE_RE.match(expanded):
            path_vars[name] = expanded

    return substitute_known(command)

# sed/perl-style substitution: `s<delim>pattern<delim>replacement<delim>[flags]`.
# Stripped before path extraction so the regex bodies of `sed 's/.../.../g'`,
# `perl -pe 's|...|...|'` etc. don't get scanned for absolute paths.
# Defined once in `safety.py` (argument-boundary aware); see the comment there.
_SED_SUBST_RE = _SAFETY_SED_SUBST_RE

# Bare system roots that almost never represent a real user write/read target.
# When the regex catches one of these (typically because of shell punctuation
# like `cd /; ls` collapsing to `/` after rstrip), we drop it rather than
# triggering a permission denial that confuses both the LLM and the user.
_SYSTEM_ROOT_NOISE: frozenset[str] = frozenset({
    "/",
    "/.",
    "/bin", "/sbin", "/usr", "/etc", "/var", "/opt", "/lib", "/lib64",
    "/proc", "/sys", "/run", "/boot", "/dev",
    "/private", "/Library", "/System", "/Applications",
    "/cores", "/Volumes", "/Network", "/tmp",
})


def _classify_quoted_path(
    body: str, home: str, *, posix: bool, environment: Mapping[str, str] | None = None,
) -> str | None:
    """Return the absolute path a quoted token resolves to, or None.

    Supports POSIX absolute (`/...`), Windows drive letter (`C:\\...`,
    `C:/...`), bare `~`, `~/...`, bare `$HOME`, and `$HOME/...`. The body
    may contain spaces — the caller is responsible for having already
    pulled it from a balanced quoted segment.
    """
    if not body:
        return None
    if not posix and _WINDOWS_ENV_RE.search(body):
        body = expand_windows_operand(body, os.environ if environment is None else environment)
    if body.startswith("/"):
        return body
    if _WIN_DRIVE_RE.match(body):
        return body
    if body == "~":
        return home
    if body.startswith("~/") or (not posix and body.startswith("~\\")):
        return home + body[1:]
    if body in ("$HOME", "${HOME}"):
        return home
    if body.startswith(("$HOME/", "$HOME\\")):
        return home + body[5:]
    if body.startswith(("${HOME}/", "${HOME}\\")):
        return home + body[7:]
    return None


_MUTATORS = frozenset({
    "mkdir", "ln", "truncate", "chmod", "chown", "rmdir", "unlink", "export-csv",
    "start-transcript", "cp", "mv", "rsync", "tee", "dd", "install", "scp", "rm",
    "set-content", "add-content", "out-file", "clear-content", "new-item", "set-item",
    "copy-item", "move-item", "rename-item", "remove-item",
})


def shell_mutates(invocation: ShellInvocation) -> bool:
    name = invocation.command_name
    if name == "tar":
        return any(
            arg in {"--create", "--extract"} or re.fullmatch(r"-[a-zA-Z]*[cx][a-zA-Z]*", arg)
            for arg in invocation.arguments
        )
    if name == "sed":
        return any(arg.startswith(("-i", "--in-place")) for arg in invocation.arguments)
    return name in _MUTATORS or (invocation.windows and name in {"xcopy", "replace"})

# PowerShell 的静态方法调用会在括号处分段。只识别写方法的首个字面路径参数。
_POWERSHELL_FILE_WRITE_RE = re.compile(
    r"""(?:^|[;\n])\s*(?:\$null\s*=\s*)?\[(?:System\.)?IO\.File\]::"""
    r"""(?:WriteAll(?:Text|Lines|Bytes)|AppendAll(?:Text|Lines))\s*\(\s*"""
    r"""(?:(?P<quote>['"])(?P<literal>[^'"$\x60\r\n]+)(?P=quote)|"""
    r""""(?P<variable>\$(?:HOME|\{HOME\}|env:\w+|\{env:\w+\})(?:[\\/][^'"$\x60\r\n]*)?)")\s*,""",
    re.IGNORECASE,
)

_SOFFICE_REFERENCES = frozenset({
    "$BOX_AGENT_SOFFICE", "${BOX_AGENT_SOFFICE}",
    "${BOX_AGENT_SOFFICE:-soffice}", "${BOX_AGENT_SOFFICE:-libreoffice}",
})


def _expand_soffice_fallback(
    word: str, expanded: str, raw_word: str | None, known_variables: tuple[tuple[str, str], ...],
) -> str:
    # The shell inspector already preserves quoting and local assignments for
    # ordinary references. Only its unsupported, exact host fallback needs
    # resolving here, using bindings from this invocation, never ambient env.
    if word.startswith("${BOX_AGENT_SOFFICE:-") and expanded == word:
        if raw_word in {word, f'"{word}"'}:
            return dict(known_variables).get("BOX_AGENT_SOFFICE") or word.split(":-", 1)[1][:-1]
        if raw_word is None:
            raise ValueError("Cannot verify LibreOffice path: unknown shell quoting")
    return expanded


def _soffice_path_argument(value: str) -> str:
    """Decode LibreOffice's local file URLs without exempting them from scope checks."""
    if any(char in value for char in ("\x00", "\r", "\n", "\t")):
        raise ValueError("Cannot verify LibreOffice path: unresolved or invalid path argument")
    if value.lower().startswith("file:"):
        uri = urlsplit(value)
        if (
            uri.netloc.lower() not in {"", "localhost"}
            or uri.query
            or uri.fragment
            or re.search(r"%(?![0-9a-fA-F]{2})", uri.path)
        ):
            raise ValueError("Cannot verify LibreOffice path: expected a local file URL")
        value = unquote(uri.path, errors="strict")
        if os.name == "nt" and re.match(r"^/[A-Za-z]:/", value):
            value = value[1:]
        if not Path(value).is_absolute() or any(char in value for char in ("\x00", "\r", "\n", "\t")):
            raise ValueError("Cannot verify LibreOffice path: expected an absolute local file URL")
    elif re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", value):
        raise ValueError("Cannot verify LibreOffice path: expected a filesystem path")
    return value


def extract_relative_shell_paths(
    command: str,
    workspace_dir: str | Path | None,
    *,
    environment: Mapping[str, str] | None = None,
    posix: bool,
    skills_root: Path | None = None,
) -> dict[str, bool]:
    """Resolve relative operands and record shell path read/write roles.

    Use the shell inspector's quoting, variable and directory-change facts.
    Absolute operands also retain their invocation's role, so a later mutator
    does not turn an earlier directory or executable read into a write.
    This remains a command guard, not a sandbox for arbitrary program code.
    """
    initial = Path(workspace_dir or Path.cwd()).resolve()
    environment = {**(os.environ if environment is None else environment), "PWD": str(initial)}
    command, posix = prepare_shell_path_command(command, posix=posix)
    home = shell_home(environment, posix=posix)
    # 与绝对路径扫描使用相同的 HOME 默认值。
    environment.setdefault("HOME", home)
    inspection = inspect_shell_path_arguments(
        _mask_windows_cmd_switches(command), environment=environment, posix=posix,
    )
    paths: dict[str, bool] = {}
    read_operands: set[str] = set()
    directories: dict[tuple[str, ...], tuple[Path, ...]] = {(): (initial,)}
    # These builtins cannot create a missing directory. Avoid inventing a
    # successful cd for every missing target when the tree stays unchanged.
    directory_tree_stable = not inspection.ambiguous_regions and all(
        not invocation.prefix
        and invocation.executable.lower() in {
            "cd", "set-location", "echo", "printf", "pwd", "true", "false",
            "write-output", "write-host",
        }
        for invocation in inspection.invocations
    )

    def working_directories(changes: tuple[str, ...]) -> tuple[Path, ...]:
        if changes in directories:
            return directories[changes]
        current = (initial,)
        for change in changes:
            if change == UNRESOLVED_DIRECTORY:
                # 绝对操作数仍可判权；相对写入由 include 拒绝。
                continue
            possible: dict[Path, None] = {}
            for cwd in current:
                target = Path(change)
                target = target if target.is_absolute() else cwd / target
                paths.setdefault(str(target), False)
                available = target.is_dir() and os.access(target, os.X_OK)
                if available or not directory_tree_stable:
                    possible[target.resolve()] = None
                if not available:
                    # An earlier command can create it; a failed cd also leaves
                    # the original cwd active when commands use semicolons.
                    possible[cwd] = None
            if len(possible) > 128:
                raise ValueError(
                    "Too many uncertain shell directories; use absolute paths or separate commands"
                )
            current = tuple(possible)
        directories[changes] = current
        return current

    def record(key: str, write: bool, navigation: bool) -> None:
        paths[key] = paths.get(key, False) or write
        if not write and not navigation:
            read_operands.add(key)

    def include(
        value: str, changes: tuple[str, ...], *, write: bool = False, force: bool = False,
        absolute: bool = True, path_operand: bool = False, navigation: bool = False,
    ) -> None:
        if value.startswith("-") and not path_operand:
            _, equals, value = value.partition("=")
            if not equals:
                return
        if not value or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", value):
            return
        if not path_operand and value.startswith("~"):
            value = _classify_quoted_path(value, home, posix=posix) or value
        if write and not posix and _WINDOWS_ENV_RE.search(value):
            raise ValueError("Access denied: cannot resolve Windows path variable")
        path = Path(value)
        if path.is_absolute() or value.startswith("/") or (not posix and _WIN_DRIVE_RE.match(value)):
            if absolute and (force or (
                value not in _SYSTEM_ROOT_NOISE
                and value not in {"/dev/null", "/dev/stdin", "/dev/stdout", "/dev/stderr"}
            )):
                record(value, write, navigation)
            return
        if value.startswith("~") and not path_operand:
            if write and not (posix and value.startswith("~\\")):
                include(str(path.expanduser()), changes, write=True, force=True, path_operand=True)
            return  # Existing absolute-path extraction expands these operands.
        if write and UNRESOLVED_DIRECTORY in changes:
            raise ValueError("Access denied: unresolved working directory for relative write")
        path_shaped = force or (write and (not posix or bool(changes))) or value in {".", ".."} or "/" in value or (
            os.name == "nt" and "\\" in value
        )
        for cwd in working_directories(changes):
            target = cwd / path
            if path_shaped or target.is_symlink():
                record(str(target), write, navigation)

    if not posix:
        for match in _POWERSHELL_FILE_WRITE_RE.finditer(inspection.shell_text):
            target = expand_windows_operand(match["literal"] or match["variable"], environment)
            include(target, (), write=True, force=True)

    has_mutator = False
    for invocation in inspection.invocations:
        working_directories(invocation.directory_changes)
        executable = invocation.expand_word(invocation.executable_index, invocation.executable)
        soffice_reference = invocation.executable in _SOFFICE_REFERENCES
        if soffice_reference:
            raw = invocation.raw_words[invocation.executable_index] if invocation.raw_words else None
            executable = _expand_soffice_fallback(
                invocation.executable, executable, raw, invocation.known_variables,
            )
        include(
            executable, invocation.directory_changes,
            absolute=soffice_reference, force=soffice_reference,
        )
        name = invocation.command_name
        soffice_name = Path(executable).name.lower().removesuffix(".exe")
        soffice = soffice_reference or soffice_name in {"soffice", "libreoffice"} or (
            environment is not None and executable == environment.get("BOX_AGENT_SOFFICE")
        )
        if soffice and UNRESOLVED_DIRECTORY in invocation.directory_changes:
            raise ValueError("Cannot verify LibreOffice path: unresolved working directory; use a separate Bash call")
        if name in {"echo", "printf", "write-output", "write-host"}:
            continue  # Their arguments are text; redirections are checked below.
        changes_directory = name in {"cd", "set-location", "pushd"}
        writes = shell_mutates(invocation)
        has_mutator |= writes
        symbolic_target = None
        if name == "ln" and any(
            arg == "--symbolic" or (arg.startswith("-") and not arg.startswith("--") and "s" in arg)
            for arg in invocation.arguments
        ):
            # A symbolic-link target is stored as text relative to the link's
            # parent, not read relative to the command cwd.
            symbolic_target = next(
                (i for i, arg in enumerate(invocation.arguments) if not arg.startswith("-")), None,
            )
        soffice_output = False
        soffice_outdir = False
        script_indices = _shell_script_indices(invocation)
        python_index = python_source_argument_index(invocation, inspection)
        for index, argument in enumerate(invocation.arguments):
            word_index = invocation.executable_index + 1 + index
            if index == symbolic_target:
                # ln -s TARGET LINK 只把 TARGET 存作文本。为绝对路径保留读角色，
                # 避免绝对路径扫描回退到整句的写权限；相对文本不按命令 cwd 解析。
                args = invocation.arguments
                if (
                    posix and index == 1 and len(args) == 3
                    and args[0] in {"-s", "--symbolic"} and not args[2].startswith("-")
                ):
                    target = invocation.expand_argument(index, argument)
                    if Path(target).is_absolute() or target.startswith("/"):
                        paths.setdefault(target, False)
                continue
            if word_index in script_indices or word_index == python_index:
                continue
            expanded = invocation.expand_argument(index, argument)
            soffice_argument = argument in _SOFFICE_REFERENCES
            if soffice_argument:
                raw = invocation.raw_words[word_index] if word_index < len(invocation.raw_words) else None
                expanded = _expand_soffice_fallback(argument, expanded, raw, invocation.known_variables)
            if soffice:
                try:
                    expanded = invocation.resolve_argument(index, argument)
                except ValueError as exc:
                    raise ValueError("Cannot verify LibreOffice path: unresolved shell argument") from exc
                previous = (
                    invocation.expand_argument(index - 1, invocation.arguments[index - 1])
                    if index else None
                )
                output = previous in {"--outdir", "-outdir"} or expanded.startswith(("--outdir=", "-outdir="))
                profile = expanded.startswith("-env:UserInstallation=")
                file_url = expanded.lower().startswith("file:")
                if output or profile or file_url:
                    value = (
                        expanded.split("=", 1)[1]
                        if profile or expanded.startswith(("--outdir=", "-outdir=")) else expanded
                    )
                    if output:
                        soffice_outdir = bool(value)
                    include(
                        _soffice_path_argument(value), invocation.directory_changes,
                        write=output or profile, force=True, path_operand=True,
                    )
                    continue
                if expanded in {"--convert-to", "-convert-to", "--print-to-file", "-print-to-file"}:
                    soffice_output = True
            touch_target = name == "touch" and not (
                (index > 0 and invocation.arguments[index - 1] in {"-r", "--reference"})
                or argument.startswith("--reference=")
            )
            include(
                expanded, invocation.directory_changes,
                write=writes or touch_target,
                force=changes_directory or soffice_argument or (soffice and Path(expanded).is_absolute()),
                path_operand=soffice and not expanded.startswith("-"), navigation=changes_directory,
            )
        if soffice_output and not soffice_outdir:
            # Both batch modes write to the invocation's cwd without --outdir.
            include(".", invocation.directory_changes, write=True, force=True)
    for redirect in inspection.redirections:
        if redirect.operator.endswith("&") and (redirect.target.isdigit() or redirect.target == "-"):
            continue
        target = redirect.expand_target()
        soffice_target = redirect.target in _SOFFICE_REFERENCES
        if soffice_target:
            target = _expand_soffice_fallback(
                redirect.target, target, redirect.raw_target, redirect.known_variables,
            )
        include(target, redirect.directory_changes, write=">" in redirect.operator, force=soffice_target)
    # 控制路径和 Skill 文件操作数仍按整句保守判定；纯目录导航和符号链接文本
    # 不是对 Skill 的文件操作。同路径也作文件操作数时，保留更严格的角色。
    if has_mutator:
        from .control_paths import control_write_error

        for name, writing in paths.items():
            if not writing and (
                control_write_error(name)
                or (name in read_operands and builtin_skill_write_error(Path(name), skills_root))
            ):
                paths[name] = True
    return paths


def extract_absolute_paths(
    command: str,
    *,
    environment: Mapping[str, str] | None = None,
    posix: bool,
) -> list[str]:
    """Extract absolute paths from a shell command (best-effort).

    Handles literal absolute paths (/...), tilde paths (~/...), and
    $HOME/${HOME} paths ($HOME/...). Tilde and $HOME are expanded to the real
    home directory. Deduplicates results.

    Quoted segments (`"..."`, `'...'`) are handled by a pre-pass so paths
    containing spaces — e.g. `cat "/Users/me/Box 工作区/file.txt"` or
    `Get-Content "C:\\Users\\foo bar\\x"` — are kept whole rather than
    truncated at the first space. Windows drive letter paths are only
    detected inside quotes.
    """
    seen: set[str] = set()
    paths: list[str] = []
    command, posix = prepare_shell_path_command(command, posix=posix, dequote=False)
    home = shell_home(environment, posix=posix)

    # Strip sed/perl substitution expressions first so the regex bodies don't
    # get mis-parsed as absolute paths (e.g. the `/g` flag at the end of
    # `sed 's|a|b|g'` or the literal `/` delimiters in `s/foo/bar/`).
    command = mask_data_heredoc_bodies(command, posix=posix)
    command = expand_inline_shell_path_variables(command, environment=environment, posix=posix)
    # Normalize shell tokens such as `"/abs/root"/slide-*.png` into one
    # quoted path before the quote-aware extractor runs. Otherwise consuming
    # the quoted prefix leaves a phantom `/slide-*.png` absolute path behind.
    command = _QUOTED_ABSOLUTE_SUFFIX_RE.sub(
        lambda match: (
            f'{match.group(1)}{match.group(2).rstrip("/")}'
            f'{match.group(3)}{match.group(1)}'
        ),
        command,
    )
    sanitized = _SED_SUBST_RE.sub(
        " ",
        mask_openssl_subject_args(
            mask_readonly_awk_programs(
                mask_readonly_sed_programs(mask_python_non_path_literals(command, posix=posix), posix=posix)
            ),
            posix=posix,
        ),
    )

    sanitized = _mask_windows_cmd_switches(sanitized)

    # Quote-aware pre-pass: extract absolute paths from `"..."` / `'...'`
    # bodies, then replace the entire quoted span (including the quote
    # chars) with whitespace so the downstream regex doesn't double-match
    # and so the lookbehind `(?<![\w}])["\']` heuristics aren't confused.
    def _consume_quoted(m: re.Match) -> str:
        body = m.group(2)
        expanded = _classify_quoted_path(body, home, posix=posix, environment=environment)
        if expanded is not None and expanded not in _SYSTEM_ROOT_NOISE \
                and expanded not in ("/dev/null", "/dev/stdin",
                                     "/dev/stdout", "/dev/stderr"):
            if expanded not in seen:
                seen.add(expanded)
                paths.append(expanded)
            return " " * (m.end() - m.start())
        return m.group(0)

    sanitized = _QUOTED_SEGMENT_RE.sub(_consume_quoted, sanitized)

    # Normalize real shell redirects (`>`, `>>`, `2>`) to whitespace so the
    # path immediately following them is picked up via the whitespace-prefix
    # branch of `_ABS_PATH_RE`. We do this only for redirects preceded by
    # whitespace/SOL/fd-digit so that `>` inside an HTML/XML tag like
    # `</strong>/g` is left alone (and therefore not treated as a path
    # boundary).
    sanitized = _REDIRECT_RE.sub(lambda m: m.group(1) + " ", sanitized)

    for m in _ABS_PATH_RE.finditer(sanitized):
        p = m.group(1).replace("\\ ", " ").rstrip(";")
        if p in ("/dev/null", "/dev/stdin", "/dev/stdout", "/dev/stderr"):
            continue
        # Drop bare system roots that almost certainly came from shell
        # punctuation collapsing the regex match (e.g. `cd /; ls` →  "/").
        # These are not real targets the AI is trying to access.
        if p in _SYSTEM_ROOT_NOISE:
            continue
        if p not in seen:
            seen.add(p)
            paths.append(p)

    tilde_paths = _TILDE_PATH_RE if posix else _WIN_TILDE_PATH_RE
    for m in tilde_paths.finditer(sanitized):
        raw = m.group(1)  # e.g. "~" or "~/Downloads"
        suffix = raw[1:]  # strip leading ~
        expanded = home + suffix
        if expanded not in seen:
            seen.add(expanded)
            paths.append(expanded)

    for m in (_HOME_VAR_RE if posix else _WIN_HOME_VAR_RE).finditer(sanitized):
        expanded = home + m.group(1)
        if expanded not in seen:
            seen.add(expanded)
            paths.append(expanded)
    if not posix:
        for m in _WIN_ENV_PATH_RE.finditer(sanitized):
            expanded = expand_windows_operand(m[0], os.environ if environment is None else environment)
            if expanded not in seen and (Path(expanded).is_absolute() or _WIN_DRIVE_RE.match(expanded)):
                seen.add(expanded)
                paths.append(expanded)

    # Unquoted Windows drive-letter paths (`C:\…`, `D:/…`). Quoted variants
    # are already consumed by the quote-aware pre-pass. Backslash-trailing
    # punctuation that some shells append (e.g. `;`) is stripped.
    for m in _WIN_DRIVE_PATH_RE.finditer(sanitized):
        p = m.group(1).rstrip(";")
        if p not in seen:
            seen.add(p)
            paths.append(p)

    return paths
