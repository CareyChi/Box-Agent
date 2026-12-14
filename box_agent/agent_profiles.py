"""Named working styles layered on the original Box-Agent identity."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from dataclasses import asdict, dataclass, fields, replace
import hashlib
import json
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any, Callable

import yaml

from .cli_settings import AGENT_ALIASES, CLISettings, write_json
from .agent_types import AgentTypeDefinition
from .execution_profile import EXECUTION_INSTRUCTIONS as _EXECUTION_INSTRUCTIONS, restore_policy_context
from .schema import Message
from .settings_store import read_settings_layers
from .user_paths import box_agent_home

if TYPE_CHECKING:
    from .agent import AgentRunOptions
    from .tools.base import Tool


@dataclass(frozen=True)
class AgentProfile:
    name: str
    description: str = ""
    instructions: str = ""
    model: str | None = None
    effort: str | None = None
    permission_mode: str | None = None
    tools: tuple[str, ...] | None = None
    mcp_servers: tuple[str, ...] | None = None
    skills: tuple[str, ...] | None = None
    execution_profile: str = "standard"
    auto_compact: bool | None = None
    compact_threshold: float | None = None
    extends: str | None = None
    source: str = "builtin"

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", self.name) is None:
            raise ValueError("Agent name must contain 1–64 letters, digits, underscores or hyphens")
        object.__setattr__(self, "name", AGENT_ALIASES.get(self.name, self.name))
        if not isinstance(self.description, str) or not isinstance(self.instructions, str):
            raise ValueError("Agent description and instructions must be text")
        if self.extends is not None and (not isinstance(self.extends, str) or not self.extends.strip()):
            raise ValueError("Agent extends must name a parent Agent")
        CLISettings(
            agent=self.name, model=self.model, effort=self.effort,
            permission_mode=self.permission_mode or "default",
            execution_profile=self.execution_profile,
            auto_compact=True if self.auto_compact is None else self.auto_compact,
            compact_threshold=self.compact_threshold,
        )
        for key in ("tools", "mcp_servers", "skills"):
            value = getattr(self, key)
            if value is not None:
                if not isinstance(value, (list, tuple)) or any(not isinstance(v, str) or not v.strip() for v in value):
                    raise ValueError(f"{key} must be a list of nonempty names")
                object.__setattr__(self, key, tuple(dict.fromkeys(value)))
        if self.source == "project" and self.permission_mode == "full":
            raise ValueError("Project agents cannot enable full access")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_CLAW = (
    "Inspect the relevant project instructions and nearby code before changing it. "
    "For substantial tasks, maintain a short actionable plan and report concrete progress. "
    "Use precise file edits, preserve unrelated work, and verify the requested behavior. "
    "Continue through implementation and relevant verification; describe real blockers clearly."
)
_CODEX = (
    "Work toward the user's requested outcome autonomously. Discover code with targeted searches "
    "and batch independent reads. Keep dependent mutations sequential. Match the project's conventions, "
    "make focused changes, run relevant tests, and inspect the final diff. Report evidence and remaining "
    "limitations without claiming tests or deployment steps that were not performed."
)
_HYBRID = (
    _CLAW + " " + _CODEX + " Reuse files and tool results already present in context. Request only relevant "
    "ranges of large files and bounded command output. Delegate independent tasks with explicit ownership "
    "and concise handoffs. Preserve goals, decisions, changed files, failed approaches and pending actions "
    "across compaction; reopen an original source when exact details are needed."
)
BUILTIN_PROFILES = {
    "original": AgentProfile("original", "Original Box-Agent behavior"),
    "clawcode": AgentProfile("clawcode", "Interactive coding and task planning", _CLAW),
    "codex": AgentProfile("codex", "Autonomous engineering and verified changes", _CODEX),
    "hybrid": AgentProfile("hybrid", "Engineering workflow with context efficiency", _HYBRID),
}
_PROFILE_KEYS = frozenset(field.name for field in fields(AgentProfile)) - {"source"}


def build_profile_suffix(profile: AgentProfile) -> str:
    if profile.name == "original" or not profile.instructions.strip():
        return ""
    return "## Selected working profile\n\n" + profile.instructions.strip()


class AgentRegistry:
    def __init__(self, workspace: str | Path, home: Path | None = None) -> None:
        self.workspace = Path(workspace)
        self.home = Path(home or box_agent_home())

    def _directory(self, scope: str) -> Path:
        if scope == "user":
            return self.home / "agents"
        if scope == "project":
            return self.workspace / ".box-agent" / "agents"
        raise ValueError("scope must be user or project")

    @staticmethod
    def _read(path: Path) -> dict[str, Any]:
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".md":
            match = re.match(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|$)(.*)\Z", text, re.DOTALL)
            if match is None:
                raise ValueError(f"Markdown Agent requires YAML frontmatter: {path}")
            value = yaml.safe_load(match[1])
            if not isinstance(value, dict):
                raise ValueError(f"Agent frontmatter must be an object: {path}")
            value["instructions"] = match[2].strip()
        else:
            value = yaml.safe_load(text)
        if not isinstance(value, dict):
            raise ValueError(f"Agent profile must be an object: {path}")
        unknown = value.keys() - _PROFILE_KEYS
        if unknown:
            raise ValueError(f"Unknown Agent fields: {', '.join(sorted(unknown))}")
        value.setdefault("name", path.stem)
        return value

    def _definitions(self, *, paths: dict[str, Path] | None = None,
                     user_definitions: dict[str, dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
        definitions = {name: profile.to_dict() for name, profile in BUILTIN_PROFILES.items()}
        for scope in ("user", "project"):
            directory = self._directory(scope)
            names = set()
            for path in sorted(directory.glob("*")):
                if path.suffix not in (".yaml", ".yml", ".json", ".md"):
                    continue
                value = self._read(path)
                name = value["name"]
                if not isinstance(name, str):
                    raise ValueError(f"Agent name must be text: {path}")
                if name in BUILTIN_PROFILES or name in AGENT_ALIASES:
                    raise ValueError(f"Built-in Agent {name!r} cannot be replaced; use extends")
                if name in names:
                    raise ValueError(f"Multiple {scope} definitions for Agent {name!r}")
                names.add(name)
                definitions[name] = {**value, "source": scope}
                if scope == "user" and user_definitions is not None:
                    user_definitions[name] = definitions[name]
                if paths is not None:
                    # 删除操作必须使用目录项本身；仅在生成来源快照时解析链接。
                    paths[name] = path
        return definitions

    def _resolve(self, name: str, definitions: dict, visiting: tuple[str, ...] = ()) -> AgentProfile:
        name = AGENT_ALIASES.get(name, name)
        if name in visiting:
            raise ValueError("Agent inheritance cycle: " + " -> ".join((*visiting, name)))
        if name not in definitions:
            raise ValueError(f"Unknown Agent: {name}")
        values = dict(definitions[name])
        parent_name = values.get("extends")
        if parent_name:
            parent = self._resolve(parent_name, definitions, (*visiting, name)).to_dict()
            instructions = "\n\n".join(x for x in (parent["instructions"], values.get("instructions", "")) if x)
            values = {**parent, **values, "instructions": instructions, "extends": None}
        return AgentProfile(**values)

    def get(self, name: str) -> AgentProfile:
        return self._resolve(name, self._definitions())

    def resolve_type(self, name: str) -> AgentTypeDefinition:
        paths: dict[str, Path] = {}
        definitions = self._definitions(paths=paths)
        profile = self._resolve(name, definitions)
        chain = []
        declared: set[str] = set()
        current = AGENT_ALIASES.get(name, name)
        while current:
            definition = definitions[current]
            chain.append(current)
            if definition["source"] == "builtin":
                defaults = AgentProfile(current).to_dict()
                declared.update(key for key, value in definition.items() if value != defaults.get(key))
            else:
                declared.update(definition)
            parent = definition.get("extends")
            current = AGENT_ALIASES.get(parent, parent) if parent else None
        chain.reverse()
        declared -= {"source", "extends"}
        values = profile.to_dict()
        values.pop("source")
        values.pop("extends")
        if "execution_profile" not in declared:
            values["execution_profile"] = None
        sources = tuple((item, definitions[item]["source"], str(paths[item].resolve()) if item in paths else "")
                        for item in chain)
        values.update(declared_fields=tuple(sorted(declared)), extends_chain=tuple(chain), sources=sources)
        revision = hashlib.sha256(json.dumps(values, ensure_ascii=False, sort_keys=True,
                                             separators=(",", ":")).encode("utf-8")).hexdigest()
        return AgentTypeDefinition(**values, revision=revision)

    def list(self) -> list[AgentProfile]:
        definitions = self._definitions()
        return [self._resolve(name, definitions) for name in definitions]

    def save(self, profile: AgentProfile, scope: str = "user") -> Path:
        if profile.name in BUILTIN_PROFILES:
            raise ValueError("Built-in Agents cannot be overwritten")
        values = profile.to_dict()
        values["source"] = scope
        AgentProfile(**values)
        values.pop("source")
        if profile.extends is not None:
            defaults = AgentProfile(profile.name).to_dict()
            values = {key: value for key, value in values.items()
                      if key in ("name", "extends") or value != defaults.get(key)}
        path = self._directory(scope) / f"{profile.name}.json"
        definitions = self._definitions()
        definitions[profile.name] = {**values, "source": scope}
        self._resolve(profile.name, definitions)
        for existing in self._directory(scope).glob(f"{profile.name}.*"):
            if existing.suffix in (".yaml", ".yml", ".md"):
                raise ValueError(f"Edit the existing Agent definition before saving a JSON replacement: {existing}")
        write_json(path, values)
        return path

    def export(self, name: str, path: str | Path) -> Path:
        profile = self.get(name)
        values = profile.to_dict()
        values.pop("source")
        values.pop("extends")
        destination = Path(path)
        write_json(destination, values)
        return destination

    @staticmethod
    def _dependents(name: str, *layers: dict[str, dict[str, Any]]) -> set[str]:
        # 用户定义即使暂被项目遮蔽，也可能再次生效。跨层保留每一条继承边。
        children: dict[str, set[str]] = {}
        for layer in layers:
            for child, definition in layer.items():
                parent = definition.get("extends")
                if isinstance(parent, str):
                    children.setdefault(parent, set()).add(child)
        dependents: set[str] = set()
        pending = [name]
        while pending:
            for child in children.get(pending.pop(), ()):
                if child != name and child not in dependents:
                    dependents.add(child)
                    pending.append(child)
        return dependents

    def delete(self, name: str, *, active_name: str | None = None) -> None:
        name = AGENT_ALIASES.get(name, name)
        if name in BUILTIN_PROFILES:
            raise ValueError("Built-in Agents cannot be deleted")
        if active_name is not None and name == AGENT_ALIASES.get(active_name, active_name):
            raise ValueError("The current Agent cannot be deleted")
        paths: dict[str, Path] = {}
        user_definitions: dict[str, dict[str, Any]] = {}
        definitions = self._definitions(paths=paths, user_definitions=user_definitions)
        if name not in definitions:
            raise ValueError(f"Unknown Agent: {name}")
        for layer in read_settings_layers(self.workspace, home=self.home):
            if layer.values.get("agent") == name:
                raise ValueError(f"Cannot delete {name}; it is the saved default in {layer.scope} settings. "
                                 "Choose another default first.")

        # 在内存中删除当前层。引用者一律保留并报出；没有引用时，只有同名回退定义需要重新解析。
        removed = definitions.pop(name)
        if removed["source"] == "user":
            del user_definitions[name]
        elif name in user_definitions:
            definitions[name] = user_definitions[name]
        dependents = self._dependents(name, definitions, user_definitions)
        if dependents:
            raise ValueError(f"Cannot delete {name}; extended by: {', '.join(sorted(dependents))}")
        if name in definitions:
            self._resolve(name, definitions)
        paths[name].unlink()

    def import_file(self, path: str | Path, scope: str = "user") -> AgentProfile:
        values = self._read(Path(path))
        profile = AgentProfile(**values, source=scope)
        if profile.name in BUILTIN_PROFILES:
            raise ValueError("Rename an exported built-in Agent before importing it")
        definitions = self._definitions()
        definitions[profile.name] = {**values, "source": scope}
        self._resolve(profile.name, definitions)
        destination = self._directory(scope) / f"{profile.name}.json"
        for existing in self._directory(scope).glob(f"{profile.name}.*"):
            if existing.suffix in (".yaml", ".yml", ".md"):
                raise ValueError(f"An Agent definition already exists: {existing}")
        write_json(destination, values)
        return self.get(profile.name)


def _profile_allows(profile: AgentProfile, tool: Any) -> bool:
    tool_id = getattr(tool, "mcp_tool_id", None)
    server = getattr(tool, "server_name", None) or getattr(tool, "_server_name", None)
    if server is None and tool_id:
        server = tool_id.removeprefix("mcp:").split("/", 1)[0]
    if server is not None and profile.mcp_servers is not None and server not in profile.mcp_servers:
        return False
    if profile.tools is not None:
        names = {tool.name, *getattr(tool, "aliases", ())}
        if not names.intersection(profile.tools) and tool.name not in ("tool_search", "call_tool"):
            return False
    return True


def _install_profile_filter(session: Any) -> None:
    agent, profile = session.agent, session.agent_profile
    manager = agent.mcp_tool_exposure
    if manager is None:
        return
    base = manager.model_tool_filter
    if getattr(base, "_working_profile_filter", False):
        base = base._base_filter

    def allowed(tool: Any) -> bool:
        return (base is None or base(tool)) and _profile_allows(profile, tool)

    allowed._working_profile_filter = True
    allowed._base_filter = base
    manager.model_tool_filter = allowed
    search = session._profile_base_tools.get("tool_search")
    if search is not None:
        search.model_tool_filter = allowed


def _project_profile_tools(session: Any, previous_tools: dict[str, Tool] | None = None) -> None:
    agent = session.agent
    previous = dict(agent.tools) if previous_tools is None else previous_tools
    profile = getattr(session, "agent_profile", None)
    if profile is not None:
        agent.tools.clear()
        agent.tools.update({
            name: tool for name, tool in session._profile_base_tools.items()
            if _profile_allows(profile, tool)
        })
        _install_profile_filter(session)
    manager = getattr(agent, "mcp_tool_exposure", None)
    if manager is not None and manager.stable_prefix and (
        len(previous) != len(agent.tools)
        or any(agent.tools.get(name) is not tool for name, tool in previous.items())
    ):
        # A host capability change invalidates v2's frozen direct targets.
        manager._stable_direct = None


def sync_profile_mcp_tools(session: Any, mcp_tools: list[Tool]) -> None:
    """Replace the live MCP set before projecting the current Agent scope."""
    from .tools.setup import sync_mcp_tools

    previous = dict(session.agent.tools)
    runtime = getattr(session, "project_mcp", None)
    if runtime is not None:
        if runtime._eager_base_bound:
            runtime.bind_existing_tools(mcp_tools)
        mcp_tools = [tool for tool in mcp_tools if getattr(tool, "server_name", None) not in runtime.shadowed_names]
        mcp_tools.extend(entry.tool for entry in runtime.owned_catalog.snapshot())
    tools = getattr(session, "_profile_base_tools", session.agent.tools)
    sync_mcp_tools(tools, mcp_tools, session.mcp_fallback_tools)
    _project_profile_tools(session, previous)


def sync_profile_native_tools(session: Any, tools: list[Tool], *, managed_type: type[Tool]) -> None:
    """Replace one native tool family, including tools hidden by an Agent."""
    previous = dict(session.agent.tools)
    base = getattr(session, "_profile_base_tools", session.agent.tools)
    fallbacks = session.mcp_fallback_tools
    for registry in (base, fallbacks):
        for name, tool in tuple(registry.items()):
            if isinstance(tool, managed_type):
                registry.pop(name)
    for tool in tools:
        if getattr(base.get(tool.name), "mcp_tool_id", None) is not None:
            fallbacks[tool.name] = tool
        else:
            base[tool.name] = tool
    _project_profile_tools(session, previous)


class _ProfileRunHook:
    def __init__(self, session: Any) -> None:
        self.session = session

    async def on_agent_start(self, **kwargs: Any) -> None:
        _install_profile_filter(self.session)


def profile_run_options(session: Any, options: AgentRunOptions) -> AgentRunOptions:
    profile = getattr(session, "agent_profile", None)
    if profile is None or profile.tools is None and profile.mcp_servers is None:
        return options
    hooks = [hook for hook in (options.hooks or ()) if not isinstance(hook, _ProfileRunHook)]
    return replace(options, hooks=[*hooks, _ProfileRunHook(session)])


def assert_profile_skill_allowed(session: Any, name: str) -> None:
    profile = getattr(session, "agent_profile", None)
    if profile is not None and profile.skills is not None and name not in profile.skills:
        raise ValueError(f"Skill {name!r} is not allowed by Agent {profile.name!r}")


def current_policy_messages(session: Any) -> tuple[Message, ...]:
    """Build the selected live policy without reapplying its capabilities."""
    active = {message.name for message in session.agent.messages if message.source == "runtime"}
    messages = []
    profile = getattr(session, "agent_profile", None)
    if profile is not None:
        suffix = build_profile_suffix(profile)
        additional = getattr(session, "_profile_additional_instructions", "")
        if additional:
            suffix = (suffix + "\n\n" + additional if suffix
                      else "## Additional instructions\n\n" + additional)
        if suffix or getattr(session, "_profile_instruction_required", False) or "agent_profile" in active:
            messages.append(Message(
                role="user", source="runtime", name="agent_profile",
                content="Working profile changed. This supersedes earlier profile-specific instructions.\n\n"
                        + (suffix or "Use the original working instructions for subsequent tasks."),
            ))
    execution = getattr(session, "_cli_execution_profile", getattr(session, "execution_profile", "standard"))
    if (execution != "standard" or getattr(session, "_execution_instruction_required", False)
            or "execution_profile" in active):
        messages.append(Message(
            role="user", source="runtime", name="execution_profile",
            content="Execution strategy changed; this supersedes earlier execution-strategy instructions.\n\n"
                    + _EXECUTION_INSTRUCTIONS[execution],
        ))
    return tuple(messages)


def _append_policy_messages(session: Any, required: tuple[Message, ...]) -> tuple[str, ...]:
    agent, log = session.agent, session.agent.session_log
    restored = restore_policy_context(agent.messages, required)
    added = restored[len(agent.messages):]
    if added:
        agent.messages.extend(added)
        if log is not None:
            log.append_unlogged_messages(agent.messages[1:], turn=log.next_turn_number(), step=0)
            log.flush()
    return tuple(message.name for message in added)


async def restore_current_policy(session: Any) -> tuple[str, ...]:
    """Restore only absent live policy instructions and their durable messages."""
    from .session_log import run_session_write

    if session.turn_active or session.run_handle.is_active:
        raise RuntimeError("Restore working instructions after the active turn has finished")
    return await run_session_write(
        session.agent.session_log, _append_policy_messages, session, current_policy_messages(session),
    )


def set_execution_profile(session: Any, profile: str) -> dict[str, str]:
    from .execution_profile import FAST_OPTIONAL_SKILLS
    from .session_control import SessionService

    CLISettings(execution_profile=profile)
    if session.turn_active or session.run_handle.is_active:
        raise RuntimeError("Change execution strategy after the active turn has finished")
    agent = session.agent
    tools = getattr(session, "_profile_base_tools", agent.tools)
    if not hasattr(session, "_execution_base_blocks"):
        session._execution_base_blocks = {
            name: frozenset(tool.blocked_skill_names) for name, tool in tools.items()
            if hasattr(tool, "blocked_skill_names")
        }
        session._execution_selector_blocks = (
            frozenset(session.skill_selector._blocked_skill_names) if session.skill_selector is not None else frozenset()
        )
    additional = FAST_OPTIONAL_SKILLS if profile == "fast" else frozenset()
    for name, base in session._execution_base_blocks.items():
        tools[name].blocked_skill_names = base | additional
    if session.skill_selector is not None:
        session.skill_selector._blocked_skill_names = session._execution_selector_blocks | additional
    previous = getattr(session, "_cli_execution_profile", None)
    if previous is None and agent.session_log is not None:
        previous = SessionService.metadata(agent.session_log).get("execution_profile")
    session._execution_instruction_required = (
        getattr(session, "_execution_instruction_required", False)
        or profile != "standard" or previous not in (None, "standard")
    )
    session.execution_profile = profile
    session._cli_execution_profile = profile
    _append_policy_messages(session, tuple(message for message in current_policy_messages(session)
                                          if message.name == "execution_profile"))
    if session.plugin_session is not None:
        session.plugin_session.resources.state["execution_profile"] = profile
        session.plugin_session.context.options.state["execution_profile"] = profile
    metadata = {"execution_profile": profile}
    if agent.session_log is not None:
        SessionService.record_metadata(agent.session_log, metadata)
    return metadata


def _permission_tools(session: Any) -> dict[str, Tool]:
    tools = dict(getattr(session, "_profile_base_tools", session.agent.tools))
    tools.update(session.agent.tools)
    if session.plugin_session is not None:
        tools.update((tool.name, tool) for tool in session.plugin_session.resources.tools)
    return tools


def _permission_runtimes(tools: dict[str, Tool]) -> dict[int, Any]:
    from .plugins.repl.runtime import ReplRuntime

    return {id(tool.runtime): tool.runtime for tool in tools.values()
            if isinstance(getattr(tool, "runtime", None), ReplRuntime)}


def validate_permission_mode(session: Any, mode: str) -> str:
    """Validate a permission candidate before any binding or persistence changes."""
    mode = {"full_access": "full"}.get(mode, mode)
    CLISettings(permission_mode=mode)
    _check_permission_switch_activity(session, mode)
    if session.config is None:
        raise ValueError("Permission switching requires a configured Agent session")
    if mode != "full" and _permission_runtimes(_permission_tools(session)):
        from .plugins.repl.worker_sandbox import sandbox_available

        if not sandbox_available():
            raise RuntimeError("The REPL sandbox is unavailable; restart the session with default permissions")
    return mode


_LIVE_PERMISSION_MODES = frozenset({"default", "acceptEdits", "plan"})


def _permission_switch_blocked(session: Any, mode: str) -> bool:
    current_mode = getattr(session, "permission_mode", "default")
    return (session.turn_active or session.run_handle.is_active) and (
        mode not in _LIVE_PERMISSION_MODES or current_mode not in _LIVE_PERMISSION_MODES
        or (session.config is not None and session.config.tools.allow_full_access)
    )


def _check_permission_switch_activity(session: Any, mode: str) -> None:
    if _permission_switch_blocked(session, mode):
        raise RuntimeError("Change permissions after the active turn has finished")


async def set_permission_mode(
    session: Any, mode: str, *, interactive_terminal: bool = False,
    _on_committed: Callable[[dict], None] | None = None,
) -> dict[str, Any]:
    """串行准备会话权限，并在所属事件循环统一发布。"""
    mode = validate_permission_mode(session, mode)
    if not hasattr(session, "_permission_switch_lock"):
        session._permission_switch_lock = asyncio.Lock()
    async with session._permission_switch_lock:
        return await _set_permission_mode(session, mode, interactive_terminal=interactive_terminal,
                                          _on_committed=_on_committed)


async def _set_permission_mode(
    session: Any, mode: str, *, interactive_terminal: bool,
    extra_allowed_directories: tuple[str, ...] | None = None,
    _on_committed: Callable[[dict], None] | None = None,
) -> dict[str, Any]:
    from .agent_runtime import build_permission_engine
    from .session_assembly import build_session_permission_policy
    from .session_control import SessionService, session_configuration_change
    from .session_log import run_on_session_loop, run_session_write
    from .terminal_directories import directory_change_blocked, session_directories
    from .tools.permissions import GrantStore

    def check_activity() -> None:
        if extra_allowed_directories is not None and directory_change_blocked(session):
            raise RuntimeError("Change directories after the active turn has finished")
        _check_permission_switch_activity(session, mode)

    check_activity()
    full = mode == "full"
    confirm_workspace_edits = interactive_terminal and mode in ("default", "plan")
    grant_store = session.grant_store or GrantStore()
    engine = None
    if not full:
        extra_directories = (session_directories(session) if extra_allowed_directories is None
                             else extra_allowed_directories)
        policy = build_session_permission_policy(session.config, session.agent.workspace_dir, "default", None, extra_directories)
        engine = await asyncio.to_thread(build_permission_engine, policy, session.agent.workspace_dir, grant_store=grant_store)
    tools = _permission_tools(session)
    plugin_session = session.plugin_session
    runtimes = _permission_runtimes(tools)
    config = session.config.model_copy(update={
        "tools": session.config.tools.model_copy(update={"allow_full_access": full}),
    })
    bindings = []
    for tool in tools.values():
        for target in (tool, getattr(tool, "_reader", None)):
            bindings.extend(
                (target, attribute, value)
                for attribute, value in (
                    ("_perm", engine),
                    ("allow_full_access", full),
                    ("confirm_workspace_edits", confirm_workspace_edits),
                    ("bypass_dangerous_command_approval", full),
                )
                if hasattr(target, attribute)
            )
    check_activity()
    for runtime in runtimes.values():
        if runtime.sandboxed == full:
            for key in list(runtime.realms):
                await runtime.reset(key)

    plan = mode == "plan"
    exposure = session.agent.mcp_tool_exposure
    mode_changed = getattr(session, "permission_mode", None) != mode
    publish_instructions = None
    receipt = {"permission_mode": mode, "allow_full_access": full, "plan_approval": plan,
               "confirm_workspace_edits": confirm_workspace_edits}

    def publish() -> bool:
        if (_permission_switch_blocked(session, mode)
                or extra_allowed_directories is not None and directory_change_blocked(session)):
            return False
        if exposure is not None and plan:
            exposure.require_local_tools(("plan_read", "plan_write"))
        for runtime in runtimes.values():
            runtime.sandboxed = not full
        for target, attribute, value in bindings:
            setattr(target, attribute, value)
        session.config = config
        session.permission_engine = engine
        session.grant_store = grant_store
        session.agent._input_permission_engine = engine
        session.agent._input_allow_full_access = full
        session.permission_mode = mode
        session.force_plan_start = plan
        session.require_plan_approval = plan
        if extra_allowed_directories is not None:
            session._extra_allowed_directories = extra_allowed_directories
            session.agent._input_allowed_directories = extra_allowed_directories
        if plugin_session is not None:
            resources = plugin_session.resources
            resources.context.config = session.config
            resources.state.update(permission_engine=engine, grant_store=grant_store,
                                   confirm_workspace_edits=confirm_workspace_edits)
            resources.context.options.allow_full_access = full
            resources.context.options.permission_mode = "full_access" if full else "default"
            resources.context.options.state["confirm_workspace_edits"] = confirm_workspace_edits
            if extra_allowed_directories is not None:
                resources.context.options.extra_allowed_directories = extra_allowed_directories
        if exposure is not None and (mode_changed or not hasattr(exposure, "require_plan_approval_provider")):
            exposure.require_plan_approval_provider = lambda: plan
        if publish_instructions is not None:
            publish_instructions()
        if _on_committed is not None:
            _on_committed(dict(receipt))
        return True

    log = session.agent.session_log

    def commit() -> None:
        run_on_session_loop(check_activity)
        if log is not None:
            values = {"permission_mode": mode}
            if extra_allowed_directories is not None:
                values["extra_allowed_directories"] = list(extra_allowed_directories)
            metadata = SessionService.metadata(log)
            previous = {key: metadata.get(key, [] if key == "extra_allowed_directories" else None)
                        for key in values}
            SessionService.record_metadata(log, values)
        if run_on_session_loop(publish):
            return
        if log is not None:
            SessionService.record_metadata(log, previous)
        if extra_allowed_directories is not None:
            raise RuntimeError("Change directories after the active turn has finished")
        raise RuntimeError("Change permissions after the active turn has finished")

    async with AsyncExitStack() as ownership:
        if extra_allowed_directories is not None:
            await ownership.enter_async_context(session_configuration_change(session))
            instructions = getattr(session, "project_instructions", None)
            if instructions is not None:
                snapshot, publish_instructions = await ownership.enter_async_context(
                    instructions.prepare_extra_allowed_directories(extra_allowed_directories),
                )
                snapshot.require_valid()
        await run_session_write(log, commit)
    return receipt


async def apply_agent_profile(
    session: Any, profile: AgentProfile, *, apply_permissions: bool = True, apply_execution: bool = True,
) -> None:
    """Switch an idle session's working style without editing its system prefix."""
    from .context_control import configure_context
    from .session_control import SessionService
    from .session_log import run_session_write

    if session.turn_active or session.run_handle.is_active:
        raise RuntimeError("Switch Agents after the active turn has finished")
    agent = session.agent
    live_previous = getattr(session, "agent_profile", None)
    if live_previous == profile:
        await restore_current_policy(session)
        return
    if apply_permissions and profile.permission_mode is not None:
        validate_permission_mode(session, profile.permission_mode)
    previous = live_previous
    if previous is None and agent.session_log is not None:
        saved = SessionService.metadata(agent.session_log).get("agent_profile")
        if isinstance(saved, dict):
            previous = AgentProfile(**saved)
    if not hasattr(session, "_profile_base_tools"):
        session._profile_base_tools = dict(agent.tools)
        session._profile_skill_limits = {
            name: tool.allowed_skill_names for name, tool in agent.tools.items()
            if hasattr(tool, "allowed_skill_names")
        }
        session._profile_selector_filter = (
            session.skill_selector._skill_filter if session.skill_selector is not None else None
        )

    def commit() -> None:
        session._profile_instruction_required = (
            getattr(session, "_profile_instruction_required", False)
            or bool(build_profile_suffix(profile)) or previous is not None and previous.name != "original"
        )
        session.agent_profile = profile
        _append_policy_messages(session, tuple(message for message in current_policy_messages(session)
                                              if message.name == "agent_profile"))
        if agent.session_log is not None:
            SessionService.record_metadata(agent.session_log, {"agent": profile.name, "agent_profile": profile.to_dict()})
        for tool in session._profile_base_tools.values():
            if hasattr(tool, "allowed_skill_names"):
                base = session._profile_skill_limits[tool.name]
                tool.allowed_skill_names = (
                    base if profile.skills is None else frozenset(profile.skills) if base is None
                    else base.intersection(profile.skills)
                )
        if session.skill_selector is not None:
            base_filter = session._profile_selector_filter
            session.skill_selector._skill_filter = lambda skill: (
                (base_filter is None or base_filter(skill))
                and (profile.skills is None or skill.name in profile.skills)
            )
        if profile.skills is not None:
            agent.skill_runtime.select(tuple(name for name in agent.skill_runtime.selected_names if name in profile.skills))
        _project_profile_tools(session)

    await run_session_write(agent.session_log, commit)
    if apply_execution:
        set_execution_profile(session, profile.execution_profile)
    if apply_permissions and profile.permission_mode is not None:
        await set_permission_mode(session, profile.permission_mode)
    if profile.auto_compact is not None or profile.compact_threshold is not None:
        current = getattr(session, "context_policy", {})
        configure_context(
            session, auto_compact=profile.auto_compact if profile.auto_compact is not None else current.get("auto_compact", True),
            compact_threshold=profile.compact_threshold if profile.compact_threshold is not None else current.get("compact_threshold"),
            token_budget=current.get("token_budget"),
        )
