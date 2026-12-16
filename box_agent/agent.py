"""Public Agent facade.

The heavy lifting lives behind ``box_agent.runtime.run_agent_loop``.
This module keeps the public ``Agent`` API backward-compatible while
giving adapters one stable entry point for configuring and running a turn.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json
import logging
import sys
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional

from .events import (
    AgentEvent,
    ArtifactEvent,
    DoneEvent,
    ErrorEvent,
    InjectedMessageEvent,
    LLMOutputEvent,
    LogFileEvent,
    MemoryProposalEvent,
    PermissionRequestEvent,
    StepEnd,
    StepStart,
    StopReason,
    SubAgentEvent,
    SummarizationEvent,
    TokenUsageEvent,
    ToolCallStart,
)
from .context_resources import ContextResourceLedger
from .config import AgentConfig, ImageContextConfig, ToolLimitsConfig
from .image_context import ImageContext, append_image_notices
from .llm import LLMClient
from .logger import AgentLogger
from .project_context import WORKSPACE_STATEMENT_PREFIX

_prepared_project_input: ContextVar[object | None] = ContextVar("prepared_project_input", default=None)
from .kernel.context_engine import ContextTokenCalibration
from .kernel.context_types import ContextCompactionState, InitialContextTransition
from .kernel.ports import CompactEnginePort, KernelServices
from .injections import InjectionManager
from .runtime import run_agent_loop
from .schema import Message
from .session_log import SessionLog, SessionLogReplayError, run_session_write
from .session_projection import SessionProjection
from .tools.base import Tool, ToolResult, build_tool_name_index
from .tools.local_tool_exposure import LocalToolExposurePolicy, v2_capability_hints
from .tools.mcp_tool_catalog import MCPToolCatalog, get_mcp_tool_catalog
from .tools.mcp_tool_search import (
    ActivatedMCPTool,
    MCPToolExposureManager,
    ToolSearchTool,
)
from .skill_runtime import SkillRuntime
from .skill_dependencies import SkillDependencyError
from .skill_restore import select_restore_records
from .tool_result_storage import ToolResultStorage
from .cli_renderer import CliRenderer, Colors, _format_size, render_agent_events
from .session_continuation import ContinuationMessage

from box_agent.user_paths import state_path

if TYPE_CHECKING:
    from .tools.engine.call_contracts import ToolRunContext


_log = logging.getLogger(__name__)
_ACTIVE_SKILL_TOKEN_BUDGET = 32_000
_DEFAULT_AGENT_CONFIG = AgentConfig()
_DISCOVERED_WORKFLOW_GUIDANCE = (
    "Workflow documents and Skills may describe tools or APIs from another environment. "
    "Preserve their business steps, constraints, approvals and manual choices, but map the required "
    "actions to the currently available capabilities and their actual invocation schemas. "
    "A tool name or code example in a document does not make that API available here. "
    "For a capability already delivered with a tool_ref, invoke its callable_function using that "
    "reference and input_schema; do not search for an obsolete API name when an equivalent "
    "available capability already covers the action. If no equivalent exists, identify the exact gap."
)


@dataclass(frozen=True, slots=True)
class AgentRunOptions:
    """Complete per-turn integration options for :meth:`Agent.run_events`.

    Obtain a correctly populated instance with
    :meth:`Agent.default_run_options`, then use ``dataclasses.replace`` for
    host-specific overrides.  Session configuration such as tools, context
    limits, and parallelism remains owned by the ``Agent`` instance.
    """

    llm: Any
    summary_llm: Any | None = None
    is_cancelled: Callable[[], bool] | None = None
    logger: AgentLogger | None = None
    permission_negotiator: Any | None = None
    hooks: list[Any] | None = None
    memory_manager: Any | None = None
    memory_extractor: Any | None = None
    memory_turn_id: str = ""
    inject_queue: asyncio.Queue[Any] | None = None
    session_id: str = ""
    turn_id: str = ""
    title: str = ""
    force_plan_start: bool = False
    require_plan_approval: bool = False
    plan_approval: dict[str, Any] | None = None
    plan_start_text: str | None = None
    pause_after_plan_write: bool = False
    max_tool_calls: int | None = None
    max_delegated_tool_calls: int | None = None
    web_search_total_limit: int | None = None
    no_progress_limit: int | None = None
    artifact_detection_enabled: bool = True
    artifact_root_dir: str | Path | None = None  # deprecated; accepted and ignored
    cache_fingerprint_context: dict[str, Any] | None = None
    cache_fingerprint_sink: Callable[[dict[str, Any]], None] | None = None
    current_turn_text: str | None = None
    kernel_services: KernelServices | None = None
    run_control: Any | None = None
    plugins: tuple[Any, ...] = ()
    initial_context_transition: InitialContextTransition | None = None
    # Non-task turns leave capability gates and pending checkpoints untouched.
    completion_checks_enabled: bool = True
    user_stop_requested: Callable[[], bool] | None = None
    compact_engine: CompactEnginePort | None = None


@dataclass
class GoalState:
    """Lightweight session goal tracked by the interactive CLI."""

    objective: str
    status: str
    created_at: str
    updated_at: str
    evidence: list[str] = field(default_factory=list)
    progress: list[str] = field(default_factory=list)
    blocked_reason: str | None = None
    completed_by: str | None = None


def _clean_goal_text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _coerce_goal_items(value: object) -> list[str]:
    if isinstance(value, str):
        item = value.strip()
        return [item] if item else []
    if isinstance(value, (list, tuple)):
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]
    return []


def _extend_goal_items(target: list[str], items: list[str]) -> None:
    for item in items:
        if item not in target:
            target.append(item)


def goal_payload(goal: GoalState | None) -> dict | None:
    if goal is None:
        return None
    return {
        "objective": goal.objective,
        "status": goal.status,
        "createdAt": goal.created_at,
        "updatedAt": goal.updated_at,
        "evidence": list(goal.evidence),
        "progress": list(goal.progress),
        "blockedReason": goal.blocked_reason,
        "completedBy": goal.completed_by,
    }


def goal_state_from_payload(payload: object) -> GoalState | None:
    """Build a GoalState from a persisted/host-provided payload."""
    if not isinstance(payload, dict):
        return None

    objective = _clean_goal_text(payload.get("objective"))
    if not objective:
        return None

    now = datetime.now().isoformat()
    status = _clean_goal_text(payload.get("status")) or "active"
    return GoalState(
        objective=objective,
        status=status,
        created_at=_clean_goal_text(payload.get("createdAt") or payload.get("created_at")) or now,
        updated_at=_clean_goal_text(payload.get("updatedAt") or payload.get("updated_at")) or now,
        evidence=_coerce_goal_items(payload.get("evidence")),
        progress=_coerce_goal_items(payload.get("progress")),
        blocked_reason=_clean_goal_text(payload.get("blockedReason") or payload.get("blocked_reason")) or None,
        completed_by=_clean_goal_text(payload.get("completedBy") or payload.get("completed_by")) or None,
    )


def _goal_snapshot(agent: "Agent", action: str | None = None) -> dict:
    payload = {
        "type": "goal_snapshot",
        "goal": goal_payload(agent.goal),
    }
    if action is not None:
        payload["action"] = action
    return payload


def should_continue_goal_autopilot(agent: "Agent", stop_reason: str | None) -> bool:
    """Return True when an automatic continuation may safely start."""
    goal = agent.goal
    if goal is None or goal.status != "active":
        return False
    return stop_reason == "end_turn"


def goal_autopilot_progress_signature(goal: GoalState | None) -> tuple | None:
    """Return goal fields that count as autopilot progress."""
    if goal is None:
        return None
    return (
        goal.objective,
        goal.status,
        tuple(goal.progress),
        tuple(goal.evidence),
        goal.blocked_reason,
        goal.completed_by,
    )


def goal_autopilot_prompt(goal: GoalState, continuation: int, max_continuations: int) -> str:
    """Build the internal prompt used to continue an active goal."""
    progress = "\n".join(f"- {item}" for item in goal.progress[-5:])
    evidence = "\n".join(f"- {item}" for item in goal.evidence[-5:])
    context_parts = []
    if progress:
        context_parts.append(f"Recent recorded progress:\n{progress}")
    if evidence:
        context_parts.append(f"Recent evidence:\n{evidence}")
    context = "\n\n".join(context_parts)
    context_block = f"\n\n{context}" if context else ""
    return (
        f"Goal autopilot continuation {continuation}/{max_continuations}.\n"
        "The previous turn ended while the durable goal is still active. Continue "
        "working from the current conversation and workspace state without waiting "
        "for another user instruction. Verify concrete state before claiming the "
        "goal is done. If the goal is satisfied, call `goal_write` with action "
        "`complete` and non-empty `evidence`. If an external dependency blocks "
        "progress, such as missing credentials, authorization, rate limits, a "
        "third-party service outage, or required user input, call `goal_write` "
        "with action `block` and a clear `blocked_reason`. If you make verified "
        "partial progress but the goal is still not done, call `goal_write` with "
        "action `progress` before ending. Avoid retrying the same failing external "
        "operation repeatedly without new evidence or a different approach."
        f"{context_block}"
    )


class _GoalReadTool(Tool):
    """Read the current durable session goal."""

    def __init__(self, agent: "Agent"):
        self._agent = agent

    @property
    def name(self) -> str:
        return "goal_read"

    @property
    def description(self) -> str:
        return (
            "Read the current durable session goal. Use this to check whether a goal "
            "is active, paused, complete, or unset before deciding whether to continue."
        )

    @property
    def parameters(self) -> dict:
        return {"type": "object", "properties": {}}

    def compaction_state(self) -> tuple[str, str]:
        return "Goal", json.dumps(_goal_snapshot(self._agent), ensure_ascii=False)

    async def execute(self) -> ToolResult:
        goal = self._agent.goal
        if goal is None:
            return ToolResult(
                success=True,
                content="No current goal.",
                raw_output=_goal_snapshot(self._agent),
            )
        return ToolResult(
            success=True,
            content=f"Goal is {goal.status}: {goal.objective}",
            raw_output=_goal_snapshot(self._agent),
        )


class _GoalWriteTool(Tool):
    """Update the durable session goal."""

    def __init__(self, agent: "Agent"):
        self._agent = agent

    @property
    def name(self) -> str:
        return "goal_write"

    @property
    def description(self) -> str:
        return (
            "Update the durable session goal. Call action='complete' yourself when the "
            "active goal has been satisfied, and include evidence entries that name the "
            "files, tests, logs, command output, or artifacts proving completion; do not "
            "ask the user to run a slash command for completion. Use set/pause/resume/clear "
            "only when the user explicitly requests that lifecycle change. Use action='progress' "
            "to record verified progress, and action='block' with blocked_reason when external "
            "input is required."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["set", "pause", "resume", "complete", "clear", "progress", "block"],
                    "description": "Goal lifecycle operation.",
                },
                "objective": {
                    "type": "string",
                    "description": "Goal objective. Required for action='set'.",
                },
                "evidence": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Evidence for completion or progress, such as tests run, files changed, logs, or artifacts.",
                },
                "progress": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Verified progress updates to append to the goal snapshot.",
                },
                "blocked_reason": {
                    "type": "string",
                    "description": "Reason the goal is blocked. Required for action='block'.",
                },
                "completed_by": {
                    "type": "string",
                    "description": "Who or what completed the goal, for example 'model' or 'cli'.",
                },
            },
            "required": ["action"],
        }

    async def execute(
        self,
        action: str,
        objective: str | None = None,
        evidence: object = None,
        progress: object = None,
        blocked_reason: str | None = None,
        completed_by: str | None = None,
    ) -> ToolResult:
        action = (action or "").strip().lower()
        evidence_items = _coerce_goal_items(evidence)
        progress_items = _coerce_goal_items(progress)
        if action == "set":
            if not objective or not objective.strip():
                return ToolResult(success=False, error="'objective' is required for set.")
            goal = await run_session_write(
                self._agent.session_log, self._agent.set_goal, objective,
                evidence=evidence_items,
                progress=progress_items,
                blocked_reason=blocked_reason,
                completed_by=completed_by,
            )
            return ToolResult(
                success=True,
                content=f"Set goal: {goal.objective}",
                raw_output=_goal_snapshot(self._agent, action="set"),
            )

        if action == "pause":
            if await run_session_write(self._agent.session_log, self._agent.pause_goal) is None:
                return ToolResult(success=False, error="No goal to pause.")
            return ToolResult(
                success=True,
                content="Paused the current goal.",
                raw_output=_goal_snapshot(self._agent, action="pause"),
            )

        if action == "resume":
            if await run_session_write(self._agent.session_log, self._agent.resume_goal) is None:
                return ToolResult(success=False, error="No goal to resume.")
            return ToolResult(
                success=True,
                content="Resumed the current goal.",
                raw_output=_goal_snapshot(self._agent, action="resume"),
            )

        if action == "complete":
            if not evidence_items:
                return ToolResult(
                    success=False,
                    error="'evidence' is required for complete. Include files, tests, logs, command output, or artifacts.",
                )
            if await run_session_write(
                self._agent.session_log, self._agent.complete_goal,
                evidence=evidence_items,
                progress=progress_items,
                completed_by=completed_by or "model",
            ) is None:
                return ToolResult(success=False, error="No goal to complete.")
            return ToolResult(
                success=True,
                content="Marked the current goal complete.",
                raw_output=_goal_snapshot(self._agent, action="complete"),
            )

        if action == "progress":
            if not progress_items:
                return ToolResult(success=False, error="'progress' is required for progress.")
            if await run_session_write(self._agent.session_log, self._agent.update_goal_progress,
                                       progress_items, evidence=evidence_items) is None:
                return ToolResult(success=False, error="No goal to update.")
            return ToolResult(
                success=True,
                content="Updated goal progress.",
                raw_output=_goal_snapshot(self._agent, action="progress"),
            )

        if action == "block":
            reason = (blocked_reason or "").strip()
            if not reason:
                return ToolResult(success=False, error="'blocked_reason' is required for block.")
            if await run_session_write(self._agent.session_log, self._agent.block_goal, reason,
                                       evidence=evidence_items, progress=progress_items) is None:
                return ToolResult(success=False, error="No goal to block.")
            return ToolResult(
                success=True,
                content=f"Marked goal blocked: {reason}",
                raw_output=_goal_snapshot(self._agent, action="block"),
            )

        if action == "clear":
            await run_session_write(self._agent.session_log, self._agent.clear_goal)
            return ToolResult(
                success=True,
                content="Cleared the current goal.",
                raw_output=_goal_snapshot(self._agent, action="clear"),
            )

        return ToolResult(success=False, error=f"Unknown action: {action}")


class Agent:
    """Single agent with basic tools and MCP support."""

    def __init__(
        self,
        llm_client: LLMClient,
        system_prompt: str,
        tools: list[Tool],
        max_steps: int = _DEFAULT_AGENT_CONFIG.max_steps,
        workspace_dir: str = "./workspace",
        token_limit: int = 113400,
        hooks: list | None = None,
        thinking_enabled: bool = False,
        memory_promotion_enabled: bool = False,
        memory_promotion_hit_threshold: int = 5,
        memory_promotion_cooldown_days: int = 14,
        max_parallel_tools: int = 8,
        parallel_tool_timeout_seconds: float | None = 900.0,
        provider_stale_seconds: float | None = None,
        truncation_continuation_enabled: bool = True,
        max_truncation_continuations: int = 3,
        max_truncated_tool_call_retries: int = 3,
        truncated_tool_call_boost_cap: int = 32768,
        context_resource_dedup_enabled: bool = True,
        allowed_connector_ids_provider: Callable[[], frozenset[str]] | None = None,
        tool_limits: ToolLimitsConfig | None = None,
        deferred_mcp_loading_enabled: bool = True,
        session_log: SessionLog | None = None,
        enable_builtin_tools: bool = True,
        plugins: tuple[Any, ...] = (),
        skill_runtime: SkillRuntime | None = None,
        session_id: str = "",
        image_context: ImageContextConfig | None = None,
        session_projection: SessionProjection | None = None,
        tool_interface_version: int = 1,
        connector_discovery=None,
        require_browser_repl: bool = False,
    ):
        if type(tool_interface_version) is not int or tool_interface_version not in (1, 2):
            raise ValueError("unsupported tool interface version")
        resolve_interface = getattr(session_log, "resolve_tool_interface_version", None)
        self.tool_interface_version = (
            resolve_interface(tool_interface_version) if callable(resolve_interface) else tool_interface_version
        )
        self.stable_prefix = self.tool_interface_version == 2
        self.connector_discovery = connector_discovery if self.stable_prefix else None
        self._pending_skill_catalog: Message | None = None
        self._pending_tool_restore_notice = False
        from .plugins.repl.policy import model_tool_filter

        self.require_browser_repl = require_browser_repl
        allowed = model_tool_filter(tools, require_browser_repl=require_browser_repl)

        self.llm = llm_client
        self.tools = {
            tool.name: tool
            for tool in tools
            if (not deferred_mcp_loading_enabled or getattr(tool, "mcp_tool_id", None) is None)
            and (enable_builtin_tools or allowed(tool))
        }
        self.max_steps = max_steps
        self.tool_limits = tool_limits or ToolLimitsConfig()
        self.max_parallel_tools = max_parallel_tools
        self.parallel_tool_timeout_seconds = parallel_tool_timeout_seconds
        self.provider_stale_seconds = provider_stale_seconds
        self.truncation_continuation_enabled = truncation_continuation_enabled
        self.max_truncation_continuations = max_truncation_continuations
        self.max_truncated_tool_call_retries = max_truncated_tool_call_retries
        self.truncated_tool_call_boost_cap = truncated_tool_call_boost_cap
        self.context_resource_dedup_enabled = context_resource_dedup_enabled
        self.context_resource_ledger = ContextResourceLedger()
        self._context_token_calibration = ContextTokenCalibration()
        self._context_compaction_state = ContextCompactionState()
        self.activated_mcp_tools: OrderedDict[str, ActivatedMCPTool] = OrderedDict()
        self.activated_local_tools: OrderedDict[str, Tool] = OrderedDict()
        self.local_tool_exposure = LocalToolExposurePolicy(
            lambda: self.tools,
            goal_provider=lambda: getattr(self, "goal", None),
            active_skills_provider=lambda: self.skill_runtime.current_active_names,
        )
        self.mcp_tool_exposure: MCPToolExposureManager | None = None
        self._allowed_connector_ids_provider = allowed_connector_ids_provider
        if enable_builtin_tools:
            # Eager MCP remains eager. Its local discovery uses an isolated empty
            # catalog so a process-global deferred server cannot leak into this mode.
            catalog = get_mcp_tool_catalog() if deferred_mcp_loading_enabled else MCPToolCatalog()
            self.mcp_tool_exposure = MCPToolExposureManager(
                catalog,
                self.activated_mcp_tools,
                activated_local_tools=self.activated_local_tools,
                deferred_local_names_provider=self.local_tool_exposure.deferred_names,
                require_local_tools=self.local_tool_exposure.require_tools,
                deferred_mcp=deferred_mcp_loading_enabled,
                allowed_connector_ids_provider=allowed_connector_ids_provider,
            )
            from .tools.mcp_loader import get_user_mcp_runtime_statuses
            self.tools["tool_search"] = ToolSearchTool(
                catalog,
                self.activated_mcp_tools,
                protected_names_provider=lambda: frozenset(
                    build_tool_name_index(
                        tool for tool in self.tools.values()
                        if getattr(tool, "mcp_tool_id", None) is None
                    )
                ),
                local_tools_provider=self.local_tool_exposure.candidate_tools,
                activated_local_tools=self.activated_local_tools,
                allowed_connector_ids_provider=allowed_connector_ids_provider,
                connector_discovery=self.connector_discovery,
                user_mcp_status_provider=(
                    get_user_mcp_runtime_statuses if deferred_mcp_loading_enabled else None
                ),
            )
            self.mcp_tool_exposure.model_tool_filter = allowed
            self.tools["tool_search"].model_tool_filter = allowed
            if self.stable_prefix:
                from .tools.tool_call_tool import CallTool
                self.tools["call_tool"] = CallTool()
                self.mcp_tool_exposure.enable_stable_prefix(self.tools["tool_search"])
            else:
                self.mcp_tool_exposure.bind_search_tool(self.tools["tool_search"])
            self.mcp_tool_exposure._live_candidates = lambda tools=self.tools: tools
        self.tool_result_storage = ToolResultStorage(
            state_path('sessions')
        )
        self.token_limit = token_limit
        self.workspace_dir = Path(workspace_dir)
        self.cancel_event: Optional[asyncio.Event] = None
        self.inject_queue: asyncio.Queue[Any] = InjectionManager()
        self.inject_queue.prepare_input = self.prepare_injected_input
        self.inject_queue.accept_input = self._remember_accepted_input
        self._input_queues = {self.inject_queue}
        self._permission_negotiator = None  # set by CLI/ACP when permission engine is active
        self._proposal_negotiator = None  # set by CLI/ACP to handle MemoryProposalEvent
        self._hooks = hooks
        self._plugins = tuple(plugins)
        self.active_tool_run_context: ToolRunContext | None = None
        self.tool_run_context_generation = 0
        self._memory_extractor = None  # set by CLI/ACP when memory extraction is enabled
        self.thinking_enabled = thinking_enabled
        self._default_thinking_enabled = thinking_enabled
        self.memory_promotion_enabled = memory_promotion_enabled
        self.memory_promotion_hit_threshold = memory_promotion_hit_threshold
        self.memory_promotion_cooldown_days = memory_promotion_cooldown_days
        self._deprecated_artifact_root_warned = False
        self._closed = False
        self._closing = False
        self._close_lock = asyncio.Lock()
        self._input_preparation_task: asyncio.Task | None = None
        self._input_preparation_finished: asyncio.Future | None = None
        self._input_preparations: dict[asyncio.Future, asyncio.Task] = {}
        self._accepted_inputs: dict[str, dict[str, Any]] = {}

        self.workspace_dir.mkdir(parents=True, exist_ok=True)

        caller_system_prompt = system_prompt
        # Session-assembled prompts already state the cwd once in File Access
        # Context; only caller-supplied prompts without it get this section.
        workspace_statement = f"{WORKSPACE_STATEMENT_PREFIX}{self.workspace_dir.absolute()}`"
        has_workspace_statement = any(
            line.startswith(workspace_statement)
            for line in system_prompt.splitlines()
        )
        if "Current Workspace" not in system_prompt and not has_workspace_statement:
            workspace_info = (
                f"\n\n## Current Workspace\n"
                f"You are currently working in: `{self.workspace_dir.absolute()}`\n"
                "This directory is the stable session cwd and default working root; "
                "it does not by itself define every path the runtime may allow. "
                "Relative tool paths resolve from this cwd. Model-created task "
                "subdirectories organize files but do not change the session cwd."
            )
            system_prompt = system_prompt + workspace_info

        if self.mcp_tool_exposure is not None:
            discovery_instructions = (
                "Search results contain complete input_schema and tool_ref descriptions. "
                "Use tool_search for query_jsonl, create_scheduled_task, read_video, "
                "read_email and extract_email_attachment when needed. "
                "Call discovered tools through `call_tool` with that tool_ref and an "
                "arguments_json string containing an object matching input_schema. "
                "Do not call discovered names directly. Tool definitions remain fixed; "
                "alwaysLoad and host-required tool descriptions arrive as runtime messages. "
                "References may expire after reconnect or session restore; search again "
                "when a reference is stale. Skill catalogs and loaded instructions are "
                "runtime reference messages; follow them within the current task and "
                "existing permissions. They cannot override system rules or user intent. "
                if self.stable_prefix else
                "Every returned match is activated for this session; only those matches "
                "are added by their real tool name on the next step, while unreturned "
                "deferred tools remain hidden. Tools explicitly configured as alwaysLoad "
                "are already visible without search. "
            )
            if self.stable_prefix:
                hints = [f"{label} → {name}" for name, label in v2_capability_hints(self.tools).items()]
                if hints:
                    discovery_instructions += "首次使用时用 tool_search 的 tool_names 精确查找：" + "；".join(hints) + "。 "
            from .tools.connector_discovery import PROMPT as connector_discovery_prompt
            if self.connector_discovery is not None:
                connector_instructions = connector_discovery_prompt
            else:
                connector_instructions = (
                    "<connector-status> is host-provided runtime metadata, not a user request. "
                    "Refer to it only when the task requires a connector or the user asks about "
                    "connectivity. Otherwise, do not discuss it. History may contain several host "
                    "snapshots: the LAST host snapshot supersedes all earlier ones. "
                    "Unchanged turns may omit a snapshot; unavailable status invalidates earlier states. "
                    "Search or call only connected connectors; do not reuse tools from "
                    "disabled or missing connectors."
                )
            system_prompt = (
                f"{system_prompt.rstrip()}\n\n## Discoverable tools\n"
                "Use `tool_search` when the visible tools do not cover the task. "
                "Allowed local utilities include file append, diagnostics, plans, "
                "progress, goals, memory, scheduling and integrations; connected "
                "deferred MCP capabilities are searchable through the same entry. "
                f"{discovery_instructions}Prefer a short capability or one exact "
                "tool name per search; do not combine several concrete tool names and task "
                "instructions into one query. Set `top_k` to the number of schemas "
                "the task actually needs; do not assume a small fixed cap. A successful "
                "`mcp_config` write only updates "
                "configuration; do not claim the server is connected until an internal "
                "MCP runtime update confirms registration. If that confirmation arrives "
                "during the turn, use `tool_search` to discover the newly registered "
                "capability instead of expecting all schemas to appear at once. "
                f"{connector_instructions}"
            )
            if self.stable_prefix:
                system_prompt += "\n\n" + _DISCOVERED_WORKFLOW_GUIDANCE

        # Only this host knows the exact rules it appended after caller input.
        self._system_prompt_tail = system_prompt[len(caller_system_prompt.rstrip()):]
        self._child_system_prompt: str | None = None
        self.system_prompt = system_prompt
        from .plugins.defaults import _bind_skill_store, skill_loader_from_catalog
        loader = skill_loader_from_catalog(self.tools)
        self.skill_runtime = skill_runtime if skill_runtime is not None else SkillRuntime(
            loader, session_log=session_log
        )
        _bind_skill_store(self.skill_runtime, session_log)
        self.skill_runtime.append_only_context = self.stable_prefix
        for tool in self.tools.values():
            if hasattr(tool, "set_parent_system_prompt"):
                tool.set_parent_system_prompt(system_prompt)
            # Give sub-agents the allowed local map and activated/eager MCP tools.
            # Parent schema visibility must not remove delegated local capability;
            # deferred MCP discovery still stays parent-owned.
            if hasattr(tool, "set_tool_provider"):
                tool.set_tool_provider(self._inherited_tools)
            if self.stable_prefix and hasattr(tool, "set_tool_exposure_provider"):
                tool.set_tool_exposure_provider(lambda manager=self.mcp_tool_exposure: manager)
            if session_log is not None and hasattr(tool, "set_parent_session_log"):
                tool.set_parent_session_log(session_log)
        self.messages: list[Message] = [Message(role="system", content=system_prompt)]
        self.logger = AgentLogger()
        self.api_total_tokens: int = 0
        self.cache_fingerprint_context: dict[str, object] = {}
        self._streaming_active: bool = False  # Track if streaming output needs trailing newline
        self.last_stop_reason: str | None = None
        self.goal: GoalState | None = None
        if enable_builtin_tools:
            self.tools["goal_read"] = _GoalReadTool(self)
            self.tools["goal_write"] = _GoalWriteTool(self)
        self.session_log = session_log
        self.code_checkpoints = None
        self.image_context = ImageContext(session_log, image_context, restore=False)
        self._pending_skill_restore: list[dict[str, Any]] = []
        self._skill_persistence_pending = False
        self._persisted_active_skill_records: list[dict[str, Any]] = []
        self._session_surface_replay_failed = False
        self.session_id = session_id.strip()
        # ``replay`` is an optional native SessionStorePort capability. A
        # third-party Store that only implements the minimal contract
        # (append / append_unlogged_messages / replace_surface / flush) has
        # nothing to restore here; the caller supplies the live surface
        # directly. Feature-detect so such a Store does not crash construction.
        _replay = getattr(self.session_log, "replay", None)
        if session_projection is not None:
            self.restore_session_projection(session_projection)
        elif self.session_log is not None and callable(_replay):
            self.restore_session_projection(_replay())
        else:
            self.restored_skills = []
        self._sync_child_system_prompt()
        bind_interface = getattr(session_log, "bind_tool_interface_version", None)
        if callable(bind_interface):
            bind_interface(self.tool_interface_version)

    def restore_session_projection(self, projection: SessionProjection) -> None:
        """Restore durable session facts without writing new history."""
        self._pending_skill_restore = []
        self.messages[:] = [self.messages[0], *projection.messages]
        self._accepted_inputs.clear()
        for queue in self._input_queues:
            queue.begin_run(discard_pending=True)
        for message in self.messages:
            self._remember_accepted_input(message.input_facts)
        self._pending_tool_restore_notice = self.mcp_tool_exposure is not None and any(
            message.name == "tool_descriptions" or
            bool(message.tool_calls)
            for message in self.messages
        )
        self.image_context.reset()
        self.image_context.model_round = getattr(projection, "model_round", 0)
        self.image_context.add_references(getattr(projection, "images", []))
        self.restore_goal(projection.goal)
        plan_tool = self.tools.get("plan_write")
        configure_plan = getattr(plan_tool, "configure_session_persistence", None)
        if callable(configure_plan):
            configure_plan(self.session_log, projection.plan)
        todo_tool = self.tools.get("todo_write")
        configure_todos = getattr(todo_tool, "configure_session_persistence", None)
        if callable(configure_todos):
            configure_todos(self.session_log, projection.todos)
        else:
            # 允许宿主只读展示已有待办，无需向模型注册工具。
            self.restored_todos = getattr(projection, "todos", [])
        # Skill state is optional session data. A damaged or older log may
        # contain null/non-object entries; ignore those entries instead of
        # letting session construction crash before the conversation can
        # continue. Object records that look like Skill facts still go
        # through restore validation so invalid field types fail closed.
        self.restored_skills = select_restore_records(projection.skills)
        self._persisted_active_skill_records = deepcopy(self.restored_skills)
        if self.restored_skills:
            try:
                self.skill_runtime.restore_records(self.restored_skills)
                restored_names = {
                    row["name"] for row in self.skill_runtime.log_records()
                }
                expected_names = {
                    row["name"] for row in self.restored_skills
                    if isinstance(row.get("name"), str)
                }
                if restored_names != expected_names:
                    # Partial ACP restoration intentionally drops records
                    # whose source is unavailable. Preserve the historical
                    # snapshot as the durable state; an empty runtime is
                    # not an explicit clear operation.
                    self._persisted_active_skill_records = deepcopy(
                        self.skill_runtime.log_records()
                    )
            except SkillDependencyError as exc:
                if exc.code != "SKILL_PROVIDER_UNAVAILABLE":
                    raise
                # Legacy callers may supply current text through the
                # tuple restore API after construction, before execution.
                self._pending_skill_restore = self.restored_skills

    @property
    def thinking_enabled(self) -> bool:
        return self._thinking_enabled

    @thinking_enabled.setter
    def thinking_enabled(self, enabled: bool) -> None:
        self._thinking_enabled = enabled
        # ACP can inspect attachments before run_events starts. Keep the proxy
        # aligned when the session is created or its thinking choice changes.
        for tool_name in ("inspect_images", "read_video"):
            set_thinking = getattr(self.tools.get(tool_name), "set_thinking_enabled", None)
            if callable(set_thinking):
                set_thinking(enabled)

    def _persist_goal(self) -> None:
        if self.session_log is None:
            return
        self.session_log.append("goal/change", {"goal": goal_payload(self.goal)})
        self.session_log.flush()

    def _next_session_turn(self) -> int:
        if self.session_log is None:
            raise RuntimeError("session log is not configured")
        next_turn_number = getattr(self.session_log, "next_turn_number", None)
        if callable(next_turn_number):
            return next_turn_number()
        # Custom stores may only expose the existing events snapshot interface.
        turns = [
            event["data"].get("turn")
            for event in self.session_log.events
            if event["type"] == "turn/start"
        ]
        numeric_turns = [turn for turn in turns if isinstance(turn, int)]
        return max(numeric_turns, default=0) + 1

    def _persist_unlogged_messages(
        self,
        *,
        turn: int,
        step: int | None,
        tool_result_metadata: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        if self.session_log is None:
            return
        self.session_log.append_unlogged_messages(
            self.messages[1:],
            turn=turn,
            step=step,
            tool_result_metadata=tool_result_metadata,
        )

    @staticmethod
    def _session_turn_reason(stop_reason: StopReason) -> dict[str, Any]:
        if stop_reason is StopReason.END_TURN:
            return {"kind": "completed"}
        if stop_reason is StopReason.CANCELLED:
            return {"kind": "aborted", "message": "cancelled"}
        if stop_reason is StopReason.ERROR:
            return {"kind": "error"}
        return {"kind": stop_reason.value}

    def _inherited_tools(self) -> dict[str, Tool]:
        if self.mcp_tool_exposure is None:
            return self.tools
        return self.mcp_tool_exposure.inherited_tools(self.tools)

    def set_child_system_prompt(self, system_prompt: str) -> None:
        """Bind a child view produced by shared session assembly."""
        self._child_system_prompt = system_prompt
        self._sync_child_system_prompt()

    def set_system_prompt(self, system_prompt: str, *, preserve_child_prompt: bool = False) -> None:
        """Replace system rules; Skill reference text is projected separately."""
        self.system_prompt = system_prompt
        if not preserve_child_prompt:
            self._child_system_prompt = None
        if self.messages and self.messages[0].role == "system":
            self.messages[0] = Message(role="system", content=system_prompt)
        self._sync_child_system_prompt()

    def update_skill_catalog(self, selector, user_input: str, *, refresh: bool = False) -> None:
        """Resolve selection now and stage metadata for the next legal request."""
        if self.stable_prefix:
            from .tools.skill_tool import GetSkillTool

            reader = self.tools.get("get_skill")
            self._pending_skill_catalog = self.skill_runtime.catalog_message(
                selector, self.messages, user_input, refresh=refresh,
                reader_description=reader.description if isinstance(reader, GetSkillTool) else "",
            )
        else:
            prompt = selector.update(user_input, refresh=refresh)
            if prompt is not None:
                self.set_system_prompt(prompt, preserve_child_prompt=True)

    def _project_system_prompt(self, prompt: str, suffixes: str | tuple[str, ...]) -> str:
        from .skill_context import effective_system_prompt

        tail = self._system_prompt_tail
        if tail and prompt.endswith(tail):
            caller_prompt = prompt[:-len(tail)]
            effective = effective_system_prompt(caller_prompt, suffixes)
            if effective != caller_prompt:
                return effective + tail
        return effective_system_prompt(prompt, suffixes)

    def _sync_child_system_prompt(self) -> None:
        suffixes = self.skill_runtime.legacy_system_suffixes
        system_prompt = self._project_system_prompt(self.system_prompt, suffixes)
        child_prompt = (
            self._project_system_prompt(self._child_system_prompt + self._system_prompt_tail, suffixes)
            if self._child_system_prompt is not None else system_prompt
        )
        for tool in self.tools.values():
            if hasattr(tool, "set_parent_system_prompt"):
                tool.set_parent_system_prompt(
                    child_prompt if getattr(tool, "accepts_child_prompt_projection", False) is True
                    else system_prompt
                )

    def activate_skill_instructions(self, skill_name: str, skill_prompt: str) -> None:
        """Deprecated host API: select ordinary reference material for this turn."""
        if skill_name.strip() and skill_prompt.strip():
            name = skill_name.strip()
            previous_sequence = self.skill_runtime.state.sequence
            replaces_pending = any(row["name"] == name for row in self._pending_skill_restore)
            order = max([previous_sequence, *(row["loadOrder"] for row in self._pending_skill_restore)]) + 1
            self.skill_runtime.register_reference(name, skill_prompt, order=order, persist=False)
            self._pending_skill_restore = [row for row in self._pending_skill_restore if row["name"] != name]
            if (replaces_pending or self.skill_runtime.state.sequence != previous_sequence
                    or self._skill_persistence_pending):
                self._persist_active_skills()

    def deactivate_skill_instructions(self, skill_name: str) -> bool:
        name = skill_name.strip()
        pending = any(row["name"] == name for row in self._pending_skill_restore)
        removed = self.skill_runtime.deactivate_reference(name) or pending
        self._pending_skill_restore = [row for row in self._pending_skill_restore if row["name"] != name]
        if removed or self._skill_persistence_pending:
            self._persist_active_skills()
        return removed

    def clear_active_skill_instructions(self) -> None:
        self.skill_runtime.clear_references()
        self._pending_skill_restore = []
        self._persist_active_skills()

    def _persist_active_skills(self) -> None:
        if self.session_log is not None:
            self._skill_persistence_pending = True
            records = {row["name"]: row for row in self._pending_skill_restore}
            records.update((row["name"], row) for row in self.skill_runtime.log_records())
            ordered = sorted(records.values(), key=lambda row: row["loadOrder"])
            if ordered == self._persisted_active_skill_records:
                self._skill_persistence_pending = False
                return
            self.session_log.append("skill/change", {
                "skills": ordered,
            })
            self.session_log.flush()
            self._persisted_active_skill_records = deepcopy(ordered)
            self._skill_persistence_pending = False

    def restore_active_skill_instructions(self, skills: list[tuple[str, str, str, int]]) -> None:
        """Restore current valid references; historical hashes remain provenance."""
        self.skill_runtime.restore_records([
            {"name": name, "prompt": prompt, "sha256": historical_hash, "loadOrder": order}
            for name, prompt, historical_hash, order in skills
        ])
        self._pending_skill_restore = []
        self._sync_child_system_prompt()

    def active_skill_diagnostics(self) -> dict[str, object]:
        """Return metadata for effective references without exposing their bodies."""
        valid = set(self.skill_runtime.active_names)
        records = [item for item in sorted(self.skill_runtime.state.reads.values(), key=lambda item: item.order)
                   if item.name in valid]
        estimated = sum(max(1, len(item.prompt) // 4) for item in records)
        return {"names": tuple(item.name for item in records),
                "hashes": tuple((item.name, item.revision) for item in records),
                "estimated_tokens": estimated, "token_budget": _ACTIVE_SKILL_TOKEN_BUDGET,
                "budget_exceeded": estimated > _ACTIVE_SKILL_TOKEN_BUDGET}

    def _restore_session_surface_after_replay_failure(self) -> None:
        """Restore committed history before accepting input or starting a turn."""
        if self._session_surface_replay_failed:
            try:
                replay = getattr(self.session_log, "replay", None)
                projection = replay() if callable(replay) else None
                if projection is None:
                    raise RuntimeError("session log is not configured")
                self.messages[:] = [self.messages[0], *projection.messages]
                self._session_surface_replay_failed = False
            except Exception as exc:
                raise SessionLogReplayError(
                    "the previous compact commit could not be replayed; refusing to continue"
                ) from exc

    async def aadd_user_input(self, value, **kwargs) -> None:
        """Shared ordered-input entry point for adapters and direct callers."""
        await self.aadd_user_message(value, **kwargs)

    def add_user_input(self, value, **kwargs) -> None:
        self.add_user_message(value, **kwargs)

    def _bind_project_hook_options(self, options=None):
        from .command_hooks import CommandHookProvider

        runtime = getattr(self, "command_hooks", None)
        if runtime is None:
            return options
        provider = getattr(self, "_command_hook_provider", None)
        if provider is None or provider.snapshot is not runtime.snapshot:
            provider = runtime.provider(tool_resolver=self.tools.get)
            self._command_hook_provider = provider
        def bind(hooks):
            owned = [hook for hook in hooks or ()
                     if isinstance(hook, CommandHookProvider) and hook.runtime is runtime]
            needed = bool(provider.get_hooks())
            if not owned and not needed or needed and owned == [provider]:
                return hooks
            return [*(hook for hook in hooks or () if hook not in owned), *([provider] if needed else [])]
        self._hooks = bind(self._hooks)
        return replace(options, hooks=bind(options.hooks)) if options is not None else None

    async def _ensure_project_services(self) -> None:
        from .session_log import run_session_io
        from .permission_rules import PermissionRulesRuntime
        from .project_approvals import ProjectApprovalStore
        from .command_hooks import CommandHookRuntime
        from .project_instructions import ProjectInstructionRuntime
        from .project_mcp import ProjectMCPRuntime
        from .mcp_input_resources import SessionResourceStore

        if getattr(self, "permission_rules", None) is None:
            approvals = await ProjectApprovalStore.open(self.workspace_dir)
            self.permission_rules = await PermissionRulesRuntime.load(self.workspace_dir, approvals=approvals)
        if getattr(self, "command_hooks", None) is None:
            self.command_hooks = await CommandHookRuntime.load(
                self.workspace_dir, self.session_id, approvals=self.permission_rules.approvals,
            )
            self._bind_project_hook_options()
            if setter := getattr(self.tools.get("sub_agent"), "set_command_hook_runtime", None):
                setter(self.command_hooks)
            self.permission_rules.notify_permission = lambda request: self.command_hooks.dispatch(
                "Notification", {"type": "permission_request", "request": request},
            )
        if getattr(self, "project_instructions", None) is None:
            self.project_instructions = ProjectInstructionRuntime(
                self.workspace_dir, extra_allowed_directories=getattr(self, "_input_allowed_directories", ()),
            )
            await self.project_instructions.refresh()
        if getattr(self, "project_mcp", None) is None:
            self.project_mcp = await ProjectMCPRuntime.load(
                self.workspace_dir, self.session_id, approvals=self.permission_rules.approvals,
                base_catalog=self.mcp_tool_exposure._catalog if self.mcp_tool_exposure is not None else None,
            )
            self._bind_project_mcp()
        if getattr(self, "input_resource_store", None) is None:
            engine = getattr(self, "_input_permission_engine", None)
            grants = getattr(engine, "_grant_store", None)
            self.input_resource_store = SessionResourceStore(self.session_log, grant_store=grants)
            await run_session_io(self.input_resource_store.restore, self.messages)
        if not getattr(self, "_agent_type_provider_bound", False):
            from .agent_profiles import AgentRegistry
            from .agent_types import ChildParentPolicy
            child = self.tools.get("sub_agent")
            if setter := getattr(child, "set_agent_type_provider", None):
                setter(AgentRegistry(self.workspace_dir).resolve_type)
            if setter := getattr(child, "set_parent_policy_provider", None):
                setter(lambda: ChildParentPolicy(thinking_enabled=self.thinking_enabled,
                    default_thinking_enabled=self.default_thinking_enabled))
            self._agent_type_provider_bound = True

    @property
    def default_thinking_enabled(self) -> bool:
        provider = getattr(self, "_default_thinking_provider", None)
        return provider() if provider is not None else self._default_thinking_enabled

    def accepted_input(self, value):
        if not value.input_id:
            return None
        history = getattr(self.session_log, "history_messages", None)
        if callable(history):
            records = (message.input_facts for _, message, _ in history())
        elif (events := getattr(self.session_log, "events", None)) is not None:
            from .session_history import effective_events
            from .session_log import project_history_messages
            records = (message.input_facts for _, message, _ in
                       project_history_messages(effective_events(events)))
        else:
            records = (*self._accepted_inputs.values(), *(message.input_facts for message in self.messages))
        for record in records:
            if record is not None and record.get("id") == value.input_id:
                if record.get("fingerprint") != value.fingerprint():
                    raise ValueError("TURN_IDEMPOTENCY_CONFLICT")
                return record
        return None

    def _remember_accepted_input(self, record):
        if (record is not None and not callable(getattr(self.session_log, "history_messages", None))
                and getattr(self.session_log, "events", None) is None):
            self._accepted_inputs[record["id"]] = deepcopy(record)

    def _require_input_open(self):
        if self._closed or self._closing:
            raise RuntimeError("agent is closed")

    @contextmanager
    def _input_preparation(self, *, exclusive=True):
        self._require_input_open()
        if exclusive and self._input_preparation_task is not None:
            raise RuntimeError("agent is preparing another input")
        task = asyncio.current_task()
        finished = asyncio.get_running_loop().create_future()
        self._input_preparations[finished] = task
        if exclusive:
            self._input_preparation_task = task
            self._input_preparation_finished = finished
        try:
            yield
        finally:
            del self._input_preparations[finished]
            if exclusive:
                self._input_preparation_task = None
                self._input_preparation_finished = None
            finished.set_result(None)

    async def aclose(self):
        if self.active_tool_run_context is not None:
            raise RuntimeError("Close the active Agent run before closing its resources")
        if asyncio.current_task() in self._input_preparations.values():
            raise RuntimeError("Close the Agent after its input preparation has finished")
        async with self._close_lock:
            if self._closed:
                return
            await self._close_input_preparation()
            await self._close_resources()

    async def _close_input_preparation(self):
        pending = tuple(self._input_preparations.items())
        if asyncio.current_task() in self._input_preparations.values():
            raise RuntimeError("Close the Agent after its input preparation has finished")
        cancel = not self._closing
        self._closing = True
        if cancel:
            for task in set(task for _, task in pending):
                task.cancel()
        for finished, _ in pending:
            await asyncio.shield(finished)
        for queue in self._input_queues:
            queue.end_run()

    async def _close_resources(self):
        from .session_log import run_session_io
        if self._closed:
            return
        if runtime := getattr(self, "project_mcp", None):
            await runtime.close()
        if hooks := getattr(self, "command_hooks", None):
            await hooks.close()
        if store := getattr(self, "input_resource_store", None):
            await run_session_io(store.close)
        self._closed = True

    def _bind_project_mcp(self) -> None:
        runtime = self.project_mcp
        runtime.on_tools_changed = self._bind_project_mcp
        runtime.allowed_connector_ids_provider = self._allowed_connector_ids_provider
        exposure = self.mcp_tool_exposure
        if exposure is not None:
            if not exposure._deferred_mcp and not runtime._eager_base_bound:
                runtime.bind_existing_tools(self.tools.values())
            exposure._catalog = runtime.catalog
            exposure._stable_direct = None
            search = self.tools.get("tool_search")
            if search is not None:
                search._catalog = runtime.catalog
            if not exposure._deferred_mcp:
                from .tools.setup import sync_mcp_tools
                sync_mcp_tools(self.tools, [entry.tool for entry in runtime.catalog.snapshot()], {})

    async def _prepare_project_input(self, record, *, submit_hook=True) -> None:
        await self._ensure_project_services()
        from .input_resources import verify_input_versions

        files = record["context"].get("files", [])
        verify_input_versions(files, self.workspace_dir, getattr(self, "_input_permission_engine", None),
                              extra_allowed_directories=getattr(self, "_input_allowed_directories", ()))
        await self.project_instructions.refresh()
        for item in files:
            await self.project_instructions.activate_authorized_path(item["path"])
        await self.project_instructions.snapshot_for_request()
        if submit_hook:
            text = "\n".join(block["text"] for block in record["blocks"] if block["type"] == "text")
            command = record.get("commandInvocation")
            payload = {"text": text, "inputId": record["id"], "inputFingerprint": record["fingerprint"]}
            if command is not None:
                payload["command"] = {"name": command["name"], "revision": command["revision"]}
            await self.command_hooks.require("UserPromptSubmit", payload)

    async def aadd_user_message(self, content, *, image_content: list[dict[str, Any]] | None = None,
                                image_source: str = "user_upload", image_context_eligible: bool = True,
                                host_connector_status: str | None = None,
                                input_facts: dict[str, Any] | None = None,
                                _submit_hook: bool = True, _prepared_input=None,
                                _command_invocation=None, _explicit_skill_invocation=False) -> None:
        with self._input_preparation():
            await self._aadd_user_message(content, image_content=image_content,
                image_source=image_source, image_context_eligible=image_context_eligible,
                host_connector_status=host_connector_status, input_facts=input_facts,
                _submit_hook=_submit_hook, _prepared_input=_prepared_input,
                _command_invocation=_command_invocation, _explicit_skill_invocation=_explicit_skill_invocation)

    async def _aadd_user_message(self, content, *, image_content=None, image_source="user_upload",
                                 image_context_eligible=True, host_connector_status=None, input_facts=None,
                                 _submit_hook=True, _prepared_input=None, _command_invocation=None,
                                 _explicit_skill_invocation=False):
        from .api.input import UserInput
        from .input_preparation import aprepare_user_input
        value = UserInput.text(content) if isinstance(content, str) else content
        if self.accepted_input(value) is not None:
            return
        prepared = _prepared_input or await aprepare_user_input(value, self,
            command_invocation=_command_invocation, explicit_skill_invocation=_explicit_skill_invocation,
            local_reply=(input_facts or {}).get("policy", {}).get("local_reply"))
        if prepared.deduplicated:
            return
        if prepared.resources is not None and prepared.resources.store is not self.input_resource_store:
            from .mcp_input_resources import rebind_resource_links
            prepared.resources.store = self.input_resource_store
            rebind_resource_links(prepared.record, self.input_resource_store)
        if input_facts is not None:
            prepared.record["policy"].update(input_facts.get("policy", {}))
            for key in ("image_result", "image_tool", "kind"):
                if key in input_facts:
                    prepared.record[key] = input_facts[key]
        input_facts = prepared.record
        image_content = [*prepared.images, *(image_content or [])]
        try:
            await self._prepare_project_input(input_facts, submit_hook=_submit_hook)
            image_content, eligible = await self._prepare_input_attachments(input_facts, image_content or [])
            image_context_eligible = image_context_eligible and eligible
            validation = await self.skill_runtime.avalidate_references(self.skill_runtime.selected_names)
            await prepared.publish()
            token = _prepared_project_input.set(self)
            try:
                with self.skill_runtime.reference_scope(validation):
                    await run_session_write(
                        self.session_log, self.add_user_message, content, image_content=image_content,
                        image_source=image_source, image_context_eligible=image_context_eligible,
                        host_connector_status=host_connector_status, input_facts=input_facts,
                    )
            finally:
                _prepared_project_input.reset(token)
        finally:
            if any((message.input_facts or {}).get("id") == input_facts["id"] for message in self.messages):
                prepared.accept()
            await prepared.close()

    async def _prepare_input_attachments(self, record, images):
        from .input_preparation import resource_image_paths
        from .input_images import prepare_image_attachments
        from .input_resources import verify_input_versions
        verify_input_versions(record["context"].get("files", []), self.workspace_dir,
            getattr(self, "_input_permission_engine", None),
            extra_allowed_directories=getattr(self, "_input_allowed_directories", ()))
        paths = resource_image_paths(record)
        if not paths or "image_result" in record:
            return images, True
        text = "\n".join(block["text"] for block in record["blocks"] if block["type"] == "text")
        prepare = getattr(self, "_input_image_preparer", None)
        result = (await prepare(paths, text) if prepare is not None else
                  await prepare_image_attachments(self, paths, text,
                      permission_engine=getattr(self, "_input_permission_engine", None),
                      allow_full_access=getattr(self, "_input_allow_full_access", False),
                      permission_negotiator=getattr(self, "_permission_negotiator", None)))
        record["image_result"] = result.text
        if result.tool_result is not None:
            record["image_tool"] = deepcopy(result.tool_result)
        return [*images, *(result.image_content or [])], result.image_context_eligible

    async def prepare_injected_input(self, message, injection):
        """Prepare facts without publishing images before cancellation is checked."""
        if message.input_facts is None:
            return
        if isinstance(message.input_facts.get("policy", {}).get("local_reply"), str):
            return
        await self._prepare_project_input(message.input_facts)
        images, eligible = await self._prepare_input_attachments(message.input_facts, list(injection.input_images))
        if images:
            def accept_images():
                refs = self.image_context.register(message, images, source="user_upload", eligible=eligible)
                message.input_facts["images"] = refs
            return accept_images

    def add_user_message(self, content, *, image_content: list[dict[str, Any]] | None = None,
                         image_source: str = "user_upload", image_context_eligible: bool = True,
                         host_connector_status: str | None = None,
                         input_facts: dict[str, Any] | None = None) -> None:
        """Add a user message and materialize selected Skills beside it."""
        self._require_input_open()
        if _prepared_project_input.get() is not self:
            from .api.input import UserInput
            from .custom_commands import load_command_catalog
            from .mcp_input_resources import has_mcp_resources
            value = UserInput.text(content) if isinstance(content, str) else content
            if self.accepted_input(value) is not None:
                return
            if has_mcp_resources(value) or load_command_catalog(self.workspace_dir).resolve(value) is not None:
                raise ValueError("Commands and MCP resources require aadd_user_input")
            hooks = getattr(self, "command_hooks", None)
            if hooks is not None:
                needs_async = any(entry.event == "UserPromptSubmit" and entry.approved
                                  for entry in hooks.snapshot.entries)
            else:
                from .command_hooks import parse_command_hook_entries
                from .settings_store import read_settings_layers
                entries = tuple(entry for entry in
                                parse_command_hook_entries(read_settings_layers(self.workspace_dir))
                                if entry.event == "UserPromptSubmit")
                needs_async = any(entry.approved for entry in entries)
                if not needs_async and entries:
                    from .project_approvals import ProjectApprovalStore
                    approvals = ProjectApprovalStore.load(self.workspace_dir)
                    needs_async = any(approvals.is_approved(entry.target) for entry in entries)
            if needs_async:
                raise ValueError("UserPromptSubmit command hooks require aadd_user_input")
        self._restore_session_surface_after_replay_failure()
        from .api.input import UserInput
        from .input_preparation import prepare_user_input
        value = UserInput.text(content) if isinstance(content, str) else content
        if input_facts is None:
            input_facts, inline_images = prepare_user_input(value, self.workspace_dir,
                getattr(self, "_input_permission_engine", None),
                extra_allowed_directories=getattr(self, "_input_allowed_directories", ()))
            image_content = [*inline_images, *(image_content or [])]
        if _prepared_project_input.get() is not self and input_facts["context"].get("files"):
            raise ValueError("File resources require aadd_user_input for project instruction preparation")
        from .input_preparation import resource_image_paths
        if resource_image_paths(input_facts) and "image_result" not in input_facts:
            raise ValueError("resource images require aadd_user_input")
        input_facts = deepcopy(input_facts)
        content = "\n".join(block["text"] for block in input_facts["blocks"] if block["type"] == "text")
        if self.goal is not None and self.goal.status == "active":
            input_facts["policy"]["goal_objective"] = self.goal.objective
        # Explicit slash/host selection is resolved at the message boundary.
        # The resulting runtime message becomes ordinary durable history, so
        # ContextEngine does not need to rediscover Skill bodies per request.
        materialize = getattr(self.skill_runtime, "materialize_selected_messages", None)
        materialized = materialize(self.messages) if callable(materialize) and not self.stable_prefix else ()
        user_message = Message(role="user", content=content, host_connector_status=host_connector_status,
                               input_facts=input_facts)
        if image_content:
            refs = self.image_context.register(user_message, image_content, source=image_source,
                                               eligible=image_context_eligible)
            input_facts["images"] = refs
            user_message.input_facts = deepcopy(input_facts)
        original_messages = list(self.messages)
        self.messages.append(user_message)
        if self.session_log is not None:
            try:
                self._persist_unlogged_messages(turn=self._next_session_turn(), step=None)
                self.session_log.flush()
            except BaseException:
                self.messages[:] = original_messages
                self._session_surface_replay_failed = True
                raise
        self._remember_accepted_input(user_message.input_facts)
        if materialized:
            skill_messages = []
            for _name, skill_content in materialized:
                skill_messages.append(Message(role="user", source="runtime", content=skill_content))
            self.messages.extend(skill_messages)
            if self.session_log is not None:
                self._persist_unlogged_messages(
                    turn=self._next_session_turn(), step=None,
                )
                self.session_log.flush()
            defer_ack = getattr(self.skill_runtime, "defer_materialized_acknowledgement", None)
            if callable(defer_ack):
                defer_ack(skill_messages)

    def seed_continuation_messages(
        self, messages: tuple[ContinuationMessage, ...], *, model_round: int = 0,
    ) -> int:
        """Seed semantic history into a fresh Agent without tool protocol state."""

        if len(self.messages) != 1 or self.messages[0].role != "system":
            return 0
        if type(model_round) is not int or model_round < 0:
            raise ValueError("invalid continuation model round")
        for message in messages:
            seeded = Message(role=message.role, content=message.content,
                             input_facts=deepcopy(message.input_facts))
            refs = deepcopy(list(message.image_refs))
            if refs:
                if self.session_log is None:
                    raise ValueError("Image continuation requires a session-owned image store")
                notices = []
                for ref in refs:
                    if ref.get("active", True) and not ref.get("evicted"):
                        try:
                            self.image_context.store.load_block(ref)
                        except (OSError, ValueError):
                            ref.update(active=False, evicted=True, evictionReason="missing_or_corrupt_file")
                    if ref.get("evicted"):
                        notices.append(self.image_context._notice(ref, ref.get("evictionReason", "unavailable")))
                if notices:
                    seeded.content = append_image_notices(seeded.content, notices)
                omitted = tuple(ref["imageId"] for ref in refs if ref.get("evicted"))
                if omitted:
                    seeded.removed_image_ids = omitted
                active = [ref for ref in refs if ref.get("active", True) and ref.get("eligible", True)
                          and not ref.get("evicted")]
                if active:
                    from .input_preparation import prepare_user_input
                    facts, _ = prepare_user_input(seeded.content, self.workspace_dir)
                    facts["images"] = active
                    seeded.input_facts = facts
                self.session_log.queue_message_images(seeded, refs)
                self.image_context.add_references(refs)
            self.messages.append(seeded)
        if model_round:
            self.image_context.model_round = model_round
            if self.session_log is not None:
                self.session_log.append("request/context", {"imageContext": {
                    "phase": "continuation", "modelRoundBaseline": model_round,
                }})
        if any(message.image_refs for message in messages) and self.session_log is not None:
            self._persist_unlogged_messages(turn=self._next_session_turn(), step=None)
            self.session_log.flush()
        for message in self.messages:
            self._remember_accepted_input(message.input_facts)
        return len(messages)

    def set_goal(
        self,
        objective: str,
        *,
        evidence: object = None,
        progress: object = None,
        blocked_reason: str | None = None,
        completed_by: str | None = None,
    ) -> GoalState:
        """Set or replace the current session goal."""
        objective = objective.strip()
        if not objective:
            raise ValueError("Goal objective cannot be empty.")
        now = datetime.now().isoformat()
        self.goal = GoalState(
            objective=objective,
            status="active",
            created_at=now,
            updated_at=now,
            evidence=_coerce_goal_items(evidence),
            progress=_coerce_goal_items(progress),
            blocked_reason=(blocked_reason or "").strip() or None,
            completed_by=(completed_by or "").strip() or None,
        )
        self._persist_goal()
        return self.goal

    def pause_goal(self) -> GoalState | None:
        """Pause the current goal, if one exists."""
        if self.goal is None:
            return None
        self.goal.status = "paused"
        self.goal.updated_at = datetime.now().isoformat()
        self._persist_goal()
        return self.goal

    def resume_goal(self) -> GoalState | None:
        """Resume the current goal, if one exists."""
        if self.goal is None:
            return None
        self.goal.status = "active"
        self.goal.blocked_reason = None
        self.goal.updated_at = datetime.now().isoformat()
        self._persist_goal()
        return self.goal

    def complete_goal(
        self,
        *,
        evidence: object = None,
        progress: object = None,
        completed_by: str | None = None,
    ) -> GoalState | None:
        """Mark the current goal complete, if one exists."""
        if self.goal is None:
            return None
        self.goal.status = "complete"
        _extend_goal_items(self.goal.evidence, _coerce_goal_items(evidence))
        _extend_goal_items(self.goal.progress, _coerce_goal_items(progress))
        self.goal.blocked_reason = None
        completed_by = (completed_by or "").strip()
        if completed_by:
            self.goal.completed_by = completed_by
        self.goal.updated_at = datetime.now().isoformat()
        self._persist_goal()
        return self.goal

    def update_goal_progress(
        self,
        progress: object,
        *,
        evidence: object = None,
    ) -> GoalState | None:
        """Append progress/evidence to the current goal, if one exists."""
        if self.goal is None:
            return None
        _extend_goal_items(self.goal.progress, _coerce_goal_items(progress))
        _extend_goal_items(self.goal.evidence, _coerce_goal_items(evidence))
        self.goal.updated_at = datetime.now().isoformat()
        self._persist_goal()
        return self.goal

    def block_goal(
        self,
        blocked_reason: str,
        *,
        evidence: object = None,
        progress: object = None,
    ) -> GoalState | None:
        """Mark the current goal blocked with an explicit reason."""
        if self.goal is None:
            return None
        reason = blocked_reason.strip()
        if not reason:
            raise ValueError("Goal blocked_reason cannot be empty.")
        self.goal.status = "blocked"
        self.goal.blocked_reason = reason
        _extend_goal_items(self.goal.evidence, _coerce_goal_items(evidence))
        _extend_goal_items(self.goal.progress, _coerce_goal_items(progress))
        self.goal.updated_at = datetime.now().isoformat()
        self._persist_goal()
        return self.goal

    def clear_goal(self) -> GoalState | None:
        """Clear the current goal and return the removed state."""
        old_goal = self.goal
        self.goal = None
        self._persist_goal()
        return old_goal

    def restore_goal(self, payload: object) -> GoalState | None:
        """Restore goal state from a persisted or host-provided payload."""
        goal = goal_state_from_payload(payload)
        self.goal = goal
        return goal

    def _apply_goal_context(self, user_content: str) -> str:
        goal = self.goal
        if goal is None:
            return user_content
        return (
            "## Active Goal\n"
            f"Objective: {goal.objective}\n\n"
            "Work toward this durable goal across turns. Treat completion as evidence-based: "
            "verify the objective against concrete files, tests, logs, command output, or artifacts "
            "before saying it is done. Keep changes scoped to the goal and the user's latest message. "
            "If the goal is satisfied, call `goal_write` with action `complete` and non-empty "
            "`evidence` before your final answer, then state the evidence that proves completion. "
            "Use `goal_write` action `progress` for verified partial progress and action `block` "
            "with `blocked_reason` when external input is required. Do not ask the user to run "
            "a slash command for this.\n\n"
            "## Latest User Message\n"
            f"{user_content}"
        )

    def inject(self, content):
        """Inject a user message into the running agent loop.

        The message is queued and will be appended to the conversation
        at the next step boundary. Call on the agent's owning event loop.
        """
        from .injections import submit_user_input
        self._require_input_open()
        return submit_user_input(content, agent=self, queue=self.inject_queue)

    async def ainject(self, content):
        from .injections import asubmit_user_input
        self._require_input_open()
        return await asubmit_user_input(content, agent=self, queue=self.inject_queue)

    def set_permission_negotiator(self, negotiator: Any | None) -> None:
        """Configure the session-level permission negotiation adapter."""
        self._permission_negotiator = negotiator

    def set_memory_extractor(self, extractor: Any | None) -> None:
        """Configure the session-level memory extraction service."""
        self._memory_extractor = extractor

    def set_memory_proposal_negotiator(self, negotiator: Any | None) -> None:
        """Configure the terminal renderer's memory proposal handler."""
        self._proposal_negotiator = negotiator

    def clear_history(self) -> int:
        """Clear conversation turns while preserving the system message.

        Returns the number of removed messages.
        """
        removed = max(0, len(self.messages) - 1)
        if self.session_log is not None:
            # Commit the reset before changing live history. Use the existing
            # Store append/flush contract; custom stores need no new method.
            self.session_log.append("surface/reset", {"reason": "agent.clear_history"})
            self.session_log.flush()
        del self.messages[1:]
        self._accepted_inputs.clear()
        for queue in self._input_queues:
            queue.begin_run(discard_pending=True)
        self.image_context.reset()
        self.context_resource_ledger.rotate_epoch()
        return removed

    def _check_cancelled(self) -> bool:
        if self.cancel_event is not None and self.cancel_event.is_set():
            return True
        return False

    def default_run_options(self) -> AgentRunOptions:
        """Return a complete snapshot of the default integration options."""
        return AgentRunOptions(
            llm=self.llm,
            summary_llm=None,
            is_cancelled=self._check_cancelled,
            logger=self.logger,
            permission_negotiator=self._permission_negotiator,
            hooks=self._hooks,
            plugins=self._plugins,
            memory_manager=getattr(self._memory_extractor, "_mgr", None),
            memory_extractor=self._memory_extractor,
            inject_queue=self.inject_queue,
            session_id=self.session_id,
            max_tool_calls=self.tool_limits.general.max_tool_calls,
            max_delegated_tool_calls=(
                self.tool_limits.general.max_delegated_tool_calls
            ),
            cache_fingerprint_context=self.cache_fingerprint_context,
        )

    # ── Event-stream API (new) ──────────────────────────────

    async def run_events(
        self,
        cancel_event: Optional[asyncio.Event] = None,
        *,
        options: AgentRunOptions | None = None,
        force_plan_start: bool | None = None,
        require_plan_approval: bool | None = None,
        plan_approval: dict | None = None,
        pause_after_plan_write: bool | None = None,
        artifact_detection_enabled: bool | None = None,
    ) -> AsyncIterator[AgentEvent]:
        """Execute the agent loop, yielding structured events.

        This is the preferred API for consumers that want fine-grained
        control over rendering (e.g. ACP, JSON-RPC, custom UIs).  Integrations
        with host-specific services should pass ``AgentRunOptions`` instead of
        calling the low-level core loop.
        """
        if self._skill_persistence_pending:
            await run_session_write(self.session_log, self._persist_active_skills)
        if self._pending_skill_restore:
            pending = self._pending_skill_restore
            await self.skill_runtime.arestore_records(pending)
            self._pending_skill_restore = []
            # ACP may deliberately drop records whose source is unavailable.
            # That is a partial restore, not an explicit user clear; keep the
            # historical snapshot as the durable fact instead of appending an
            # empty replacement at END_TURN.
            pending_names = {row["name"] for row in pending}
            restored_names = {row["name"] for row in self.skill_runtime.log_records()}
            if restored_names != pending_names:
                self._persisted_active_skill_records = deepcopy(
                    self.skill_runtime.log_records()
                )
        self._sync_child_system_prompt()
        self.skill_runtime.begin_turn()
        await self._ensure_project_services()
        effective_options = self._bind_project_hook_options(options or self.default_run_options())
        from .custom_commands import CommandInvocation
        from .invocation_capabilities import InvocationCapabilities, InvocationCapabilityEvents
        from .llm.invocation_policy import bind_invocation_model, InvocationModelEvents
        command = next(((message.input_facts or {}).get("commandInvocation")
                        for message in reversed(self.messages)
                        if message.role == "user" and message.source != "runtime"
                        and (message.input_facts or {}).get("kind") != "user_supplement"), None)
        invocation = CommandInvocation.from_snapshot(command) if command is not None else None
        ceiling = InvocationCapabilities.from_rules(self.workspace_dir, invocation.allowed_tools if invocation else None)
        invocation_model = None
        run_thinking_enabled = self.thinking_enabled
        if invocation is not None:
            invocation_model = bind_invocation_model(effective_options.llm, model=invocation.model,
                thinking_enabled=self.thinking_enabled, default_thinking_enabled=self.default_thinking_enabled,
                tools=tuple(self.tools.values()))
            effective_options = replace(effective_options, llm=invocation_model.llm,
                kernel_services=(replace(effective_options.kernel_services, llm=invocation_model.llm)
                                 if effective_options.kernel_services is not None else None))
            run_thinking_enabled = invocation_model.thinking_enabled

        if cancel_event is not None:
            self.cancel_event = cancel_event
            effective_options = replace(
                effective_options,
                is_cancelled=self._check_cancelled,
            )

        legacy_overrides: dict[str, Any] = {}
        if force_plan_start is not None:
            legacy_overrides["force_plan_start"] = force_plan_start
        if require_plan_approval is not None:
            legacy_overrides["require_plan_approval"] = require_plan_approval
        if plan_approval is not None:
            legacy_overrides["plan_approval"] = plan_approval
        if pause_after_plan_write is not None:
            legacy_overrides["pause_after_plan_write"] = pause_after_plan_write
        if artifact_detection_enabled is not None:
            legacy_overrides["artifact_detection_enabled"] = artifact_detection_enabled
        if legacy_overrides:
            effective_options = replace(effective_options, **legacy_overrides)

        if (effective_options.force_plan_start or effective_options.require_plan_approval
                or effective_options.pause_after_plan_write):
            self.local_tool_exposure.require_tools(("plan_read", "plan_write"))

        sub_agent_tool = self.tools.get("sub_agent")
        set_child_thinking = getattr(sub_agent_tool, "set_thinking_enabled", None)
        if callable(set_child_thinking):
            set_child_thinking(self.thinking_enabled)
        set_child_negotiator = getattr(
            sub_agent_tool,
            "set_permission_negotiator",
            None,
        )
        if callable(set_child_negotiator):
            set_child_negotiator(effective_options.permission_negotiator)

        self._restore_session_surface_after_replay_failure()

        session_turn = self._next_session_turn() if self.session_log is not None else None
        session_step: int | None = None
        session_turn_open = False
        session_step_open = False
        checkpoint_capture = None
        if self._pending_skill_catalog is not None:
            self.messages.append(self._pending_skill_catalog)
            self._pending_skill_catalog = None
        if self._pending_tool_restore_notice:
            self.messages.append(Message(
                role="user", source="runtime", name="tool_context",
                content="The session was restored. "
                        + ("Earlier tool_ref values have expired. " if self.stable_prefix else "")
                        + "MCP tool names may now be server-qualified. Use tool_search with "
                        "server_name and the original tool name to rediscover MCP tools, or use "
                        "fresh runtime tool descriptions. A bare native tool name still targets "
                        "the native tool; do not use it to call a same-named MCP tool. "
                        "Historical tool results remain conversation facts; do not replay completed calls.",
            ))
            self._pending_tool_restore_notice = False
        if (
            effective_options.artifact_root_dir is not None
            and not self._deprecated_artifact_root_warned
        ):
            _log.warning(
                "artifact_root_dir is deprecated and ignored; the agent uses its workspace cwd"
            )
            self._deprecated_artifact_root_warned = True

        from .context_input import DefaultContextEngine

        tool_run_context = None

        def bind_tool_run_context(context: ToolRunContext) -> None:
            nonlocal tool_run_context
            tool_run_context = context
            self.active_tool_run_context = context
            self.tool_run_context_generation += 1

        transition = effective_options.initial_context_transition
        run_arguments = dict(
            llm=effective_options.llm,
            summary_llm=effective_options.summary_llm,
            messages=self.messages,
            tools=self.tools,
            max_steps=self.max_steps,
            tool_limits=self.tool_limits,
            max_tool_calls=effective_options.max_tool_calls,
            max_delegated_tool_calls=effective_options.max_delegated_tool_calls,
            web_search_total_limit=effective_options.web_search_total_limit,
            token_limit=transition.token_limit if transition else self.token_limit,
            is_cancelled=effective_options.is_cancelled,
            run_control=effective_options.run_control,
            logger=effective_options.logger,
            workspace_dir=str(self.workspace_dir),
            permission_negotiator=effective_options.permission_negotiator,
            hooks=effective_options.hooks,
            plugins=effective_options.plugins,
            memory_manager=effective_options.memory_manager,
            memory_extractor=effective_options.memory_extractor,
            memory_turn_id=effective_options.memory_turn_id,
            memory_promotion_enabled=self.memory_promotion_enabled,
            memory_promotion_hit_threshold=self.memory_promotion_hit_threshold,
            memory_promotion_cooldown_days=self.memory_promotion_cooldown_days,
            inject_queue=effective_options.inject_queue,
            thinking_enabled=run_thinking_enabled,
            session_id=effective_options.session_id,
            turn_id=effective_options.turn_id,
            title=effective_options.title,
            max_parallel_tools=self.max_parallel_tools,
            parallel_tool_timeout_seconds=self.parallel_tool_timeout_seconds,
            provider_stale_seconds=self.provider_stale_seconds,
            force_plan_start=effective_options.force_plan_start,
            require_plan_approval=effective_options.require_plan_approval,
            plan_approval=effective_options.plan_approval,
            plan_start_text=effective_options.plan_start_text,
            pause_after_plan_write=effective_options.pause_after_plan_write,
            no_progress_limit=effective_options.no_progress_limit,
            truncation_continuation_enabled=self.truncation_continuation_enabled,
            max_truncation_continuations=self.max_truncation_continuations,
            max_truncated_tool_call_retries=self.max_truncated_tool_call_retries,
            truncated_tool_call_boost_cap=self.truncated_tool_call_boost_cap,
            artifact_detection_enabled=effective_options.artifact_detection_enabled,
            cache_fingerprint_context=effective_options.cache_fingerprint_context,
            cache_fingerprint_sink=effective_options.cache_fingerprint_sink,
            skill_engine=self.skill_runtime,
            context_engine=DefaultContextEngine(system_prompt_projector=self._project_system_prompt,
                                                image_context=self.image_context,
                                                llm=effective_options.llm,
                                                thinking_enabled=run_thinking_enabled,
                                                initial_context_transition=transition,
                                                token_calibration=self._context_token_calibration,
                                                compaction_state=self._context_compaction_state,
                                                input_permission_engine=getattr(self, "_input_permission_engine", None),
                                                input_allowed_directories=getattr(self, "_input_allowed_directories", ()),
                                                memory_owner=self),
            current_turn_text=effective_options.current_turn_text,
            context_resource_ledger=self.context_resource_ledger,
            context_resource_dedup_enabled=self.context_resource_dedup_enabled,
            tool_exposure_manager=self.mcp_tool_exposure,
            tool_result_storage=self.tool_result_storage,
            session_log=self.session_log,
            session_turn=session_turn,
            completion_checks_enabled=effective_options.completion_checks_enabled,
            _tool_run_context_sink=bind_tool_run_context,
        )
        if effective_options.kernel_services is not None:
            run_arguments["kernel_services"] = effective_options.kernel_services
        if effective_options.compact_engine is not None:
            run_arguments["compact_engine"] = effective_options.compact_engine
        own_injections = (
            self.inject_queue
            if effective_options.inject_queue is self.inject_queue
            and isinstance(self.inject_queue, InjectionManager)
            else None
        )
        if own_injections is not None:
            own_injections.begin_run()
        def record_session_event(event: AgentEvent) -> None:
            nonlocal session_step, session_step_open, session_turn_open
            if isinstance(event, StepStart):
                session_step = event.step
                self._persist_unlogged_messages(
                    turn=session_turn,
                    step=session_step,
                )
                self.session_log.append(
                    "step/start",
                    {"turn": session_turn, "step": session_step},
                )
                session_step_open = True
            elif isinstance(event, StepEnd):
                self._persist_unlogged_messages(
                    turn=session_turn,
                    step=event.step,
                )
                if session_step_open:
                    self.session_log.append(
                        "step/end",
                        {"turn": session_turn, "step": event.step},
                    )
                    self.session_log.flush()
                    session_step_open = False
            elif isinstance(event, DoneEvent):
                if event.stop_reason is StopReason.END_TURN:
                    acknowledge = getattr(
                        self.skill_runtime,
                        "acknowledge_pending_materialized",
                        None,
                    )
                    if callable(acknowledge):
                        acknowledge()
                    if self.session_log is not None:
                        self._persist_active_skills()
                self._persist_unlogged_messages(
                    turn=session_turn,
                    step=session_step,
                )
                if session_step_open:
                    self.session_log.append(
                        "step/end",
                        {"turn": session_turn, "step": session_step},
                    )
                    session_step_open = False
                self.session_log.append(
                    "turn/end",
                    {
                        "turn": session_turn,
                        "reason": self._session_turn_reason(event.stop_reason),
                    },
                )
                self.session_log.flush()
                session_turn_open = False

        from .permission_rules import PermissionRuleEvents
        from .tools.tool_rules import tool_is_hidden
        denied_rules = self.permission_rules.invocation_rules().denied
        if denied_rules:
            visible_tools = {name: tool for name, tool in self.tools.items()
                             if not tool_is_hidden(tool, denied_rules)}
            run_arguments["tools"] = visible_tools
            if effective_options.kernel_services is not None:
                run_arguments["kernel_services"] = replace(
                    effective_options.kernel_services, tool_catalog=visible_tools,
                )
        events = PermissionRuleEvents(run_agent_loop(**run_arguments), self.permission_rules,
                                      instructions=getattr(self, "project_instructions", None))
        events = InvocationCapabilityEvents(events, ceiling)
        from .mcp_input_resources import InputResourceEvents
        events = InputResourceEvents(events, self.input_resource_store)
        from .project_mcp import ProjectMCPEvents
        events = ProjectMCPEvents(events, self.project_mcp)
        if invocation_model is not None:
            events = InvocationModelEvents(events, invocation_model)
        try:
            if session_turn is not None:
                def start_turn():
                    nonlocal session_turn_open
                    self.session_log.append("turn/start", {"turn": session_turn})
                    session_turn_open = True
                    self._persist_unlogged_messages(turn=session_turn, step=None)

                await run_session_write(self.session_log, start_turn)
                if self.code_checkpoints is not None:
                    from .file_checkpoints import FileCheckpointEvents

                    checkpoint_capture = await self.code_checkpoints.begin_turn(session_turn)
                    events = FileCheckpointEvents(events, checkpoint_capture)
            async for event in events:
                # LLMOutputEvent is emitted only after the kernel has flushed
                # request/context and invoked the projection commit callback.
                # Acknowledge materialized Skill messages at this boundary so
                # ACP can attribute preloaded usage before it handles the
                # response, while cancelled or blocked requests remain
                # unacknowledged.
                if isinstance(event, LLMOutputEvent):
                    acknowledge = getattr(
                        self.skill_runtime,
                        "acknowledge_pending_materialized",
                        None,
                    )
                    if callable(acknowledge):
                        await run_session_write(self.session_log, acknowledge)
                if (isinstance(event, DoneEvent) and event.stop_reason is StopReason.CANCELLED
                        and effective_options.user_stop_requested is not None
                        and effective_options.user_stop_requested()):
                    self.messages.append(Message(
                        role="user", source="runtime", name="turn_aborted",
                        content=(
                            "<turn_aborted>\nThe user stopped this turn. Background tasks configured "
                            "to continue across turns may still be running. Interrupted commands or "
                            "remote tool calls may have partially executed. Check their state before "
                            "retrying.\n</turn_aborted>"
                        ),
                    ))
                if self.session_log is not None and session_turn is not None and isinstance(
                    event, (StepStart, StepEnd, DoneEvent),
                ):
                    await run_session_write(self.session_log, record_session_event, event)

                # Track token usage on Agent instance for backward compat
                if isinstance(event, TokenUsageEvent):
                    self.api_total_tokens = event.total_tokens
                if isinstance(event, DoneEvent):
                    write_tool = self.tools.get("write_file")
                    cleanup = getattr(write_tool, "cleanup_pending_writes", None)
                    if callable(cleanup):
                        discarded = cleanup()
                        if discarded:
                            _log.info(
                                "write_file discarded incomplete transactions: %s",
                                discarded,
                            )
                yield event
        except SessionLogReplayError:
            # The compact replacement is durable, but this Agent's in-memory
            # surface is no longer trustworthy.  Do not let the interruption
            # finalizer append the stale surface as a completed turn.
            session_turn_open = False
            self._session_surface_replay_failed = True
            raise
        finally:
            if self.active_tool_run_context is tool_run_context:
                self.active_tool_run_context = None
            try:
                close = getattr(events, "aclose", None)
                if callable(close):
                    await close()
            finally:
                for name in ("staged_file_write", "publish_artifact"):
                    cleanup = getattr(self.tools.get(name), "cleanup_pending_writes", None)
                    if callable(cleanup):
                        try:
                            cleanup()
                        except Exception as exc:
                            _log.warning("%s pending write cleanup failed: %s", name, exc)
                if own_injections is not None:
                    own_injections.end_run()
                try:
                    if (
                        self.session_log is not None
                        and session_turn is not None
                        and session_turn_open
                        and not self.session_log.failed
                    ):
                        def record_interruption():
                            self._persist_unlogged_messages(
                                turn=session_turn,
                                step=session_step,
                            )
                            if session_step_open:
                                self.session_log.append(
                                    "step/end",
                                    {"turn": session_turn, "step": session_step},
                                )
                            self.session_log.append(
                                "turn/end",
                                {"turn": session_turn, "reason": {"kind": "interrupted"}},
                            )
                            self.session_log.flush()

                        await run_session_write(self.session_log, record_interruption)
                finally:
                    if checkpoint_capture is not None:
                        await self.code_checkpoints.end_turn(checkpoint_capture)

    # ── Backward-compatible run() ───────────────────────────

    async def run(
        self,
        cancel_event: Optional[asyncio.Event] = None,
        *,
        force_plan_start: bool = False,
        require_plan_approval: bool = False,
        plan_approval: dict | None = None,
        pause_after_plan_write: bool = False,
        artifact_detection_enabled: bool = True,
        current_turn_text: str | None = None,
    ) -> str:
        """Execute agent loop with terminal rendering.

        Signature and return value are unchanged from before the refactor.
        Internally it now consumes ``run_events()``.
        """
        options = self.default_run_options()
        if current_turn_text is not None:
            options = replace(options, current_turn_text=current_turn_text)
        events = self.run_events(
            cancel_event,
            options=options,
            force_plan_start=force_plan_start,
            require_plan_approval=require_plan_approval,
            plan_approval=plan_approval,
            pause_after_plan_write=pause_after_plan_write,
            artifact_detection_enabled=artifact_detection_enabled,
        )
        return await render_agent_events(self, events)

    # ── Terminal renderer ───────────────────────────────────

    def _render_event(self, event: AgentEvent) -> None:
        """Delegate terminal rendering while preserving the legacy method."""

        renderer = getattr(self, "_cli_renderer", None)
        if renderer is None:
            renderer = CliRenderer()
            self._cli_renderer = renderer
        renderer.streaming_active = getattr(
            self,
            "_streaming_active",
            renderer.streaming_active,
        )
        renderer.render(event)
        self._streaming_active = renderer.streaming_active

    def _render_memory_search(self, raw_output: dict) -> None:
        """Delegate structured memory rendering for compatibility callers."""

        renderer = getattr(self, "_cli_renderer", None)
        if renderer is None:
            renderer = CliRenderer()
            renderer.streaming_active = getattr(self, "_streaming_active", False)
            self._cli_renderer = renderer
        renderer.render_memory_search(raw_output)

    def get_history(self) -> list[Message]:
        """Get message history."""
        return self.messages.copy()
