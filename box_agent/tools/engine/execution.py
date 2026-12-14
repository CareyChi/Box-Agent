"""Common single-attempt invocation and streaming permission continuation."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import aclosing
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from ...session_log import SessionLogDurabilityError, run_session_write
from ..base import (
    EventEmittingTool, Tool, ToolInvocationContext, ToolInvocationRejected, ToolResult,
    current_tool_cancel_checker, tool_cancellation_requested,
)
from ..bash_tool import BashTool
from ..delegated_budget import current_budgets
from ..schema_validation import validate_tool_arguments, ToolSchemaValidationError
from ..chat_references import bind_chat_references
from ..permissions import (
    InvocationPermissionGrant, PermissionDecision, bind_invocation_permission_grants, permission_request_grant,
)
from ..tool_rules import ToolRule, matching_denied_tool_rule, matching_tool_rule, parse_tool_rules

if TYPE_CHECKING:
    from .scheduler import ToolEngineRecord


# Preserve the established log category while moving the implementation out of
# the legacy core compatibility facade.
_log = logging.getLogger("box_agent.core")

MAX_TOOL_PERMISSION_RETRIES: Final[int] = 4


@dataclass(frozen=True, slots=True)
class InvocationToolRules:
    workspace: Path
    allowed: tuple[ToolRule, ...]
    denied: tuple[ToolRule, ...]
    asked: tuple[ToolRule, ...] = ()
    origins: tuple[tuple[str, str, str, str], ...] = ()
    generation: int = 0
    save_rule: Callable[[str, int], Awaitable[bool]] | None = None
    error: str | None = None
    notify_permission: Callable[[dict[str, Any]], Awaitable[Any]] | None = None


invocation_tool_rules: ContextVar[InvocationToolRules | None] = ContextVar(
    "invocation_tool_rules", default=None,
)
rule_bash_approval: ContextVar[tuple[Tool, dict[str, Any]] | None] = ContextVar(
    "rule_bash_approval", default=None,
)
_rule_ask_approval: ContextVar[tuple[Any, str, str] | None] = ContextVar("rule_ask_approval", default=None)
_permission_origin: ContextVar[tuple[dict[str, Any], str, Tool | None] | None] = ContextVar(
    "permission_origin", default=None,
)


def permission_tool_identity(request: Mapping[str, Any]) -> tuple[str, str | None, str | None] | None:
    """只在协商本次请求时提供工具身份，不向权限载荷添加展示字段。"""
    origin = _permission_origin.get()
    if origin is None or origin[0] is not request:
        return None
    _, name, tool = origin
    server = getattr(tool, "server_name", None)
    remote = getattr(tool, "remote_name", None)
    tool_id = f"mcp:{server}/{remote}" if server and remote else getattr(tool, "mcp_tool_id", None)
    return getattr(tool, "name", name), server, tool_id


def _call_key(tool, arguments, call_id=""):
    return tool, json.dumps(arguments, ensure_ascii=False, sort_keys=True, default=str), call_id


@dataclass(frozen=True, slots=True)
class _PermissionContinuation:
    tool: Tool
    request: dict[str, Any]
    grants: tuple[InvocationPermissionGrant, ...]
    ask_approval: tuple[Any, str, str] | None
    bash_approval: tuple[Tool, dict[str, Any]] | None


_permission_continuation: ContextVar[_PermissionContinuation | None] = ContextVar(
    "tool_permission_continuation", default=None,
)


class _ApprovedPermissionEvents:
    def __init__(self, events, continuation):
        self.events, self.continuation = events.__aiter__(), continuation

    def __aiter__(self):
        return self

    async def __anext__(self):
        token = _permission_continuation.set(self.continuation)
        try:
            return await self.events.__anext__()
        finally:
            _permission_continuation.reset(token)

    async def aclose(self):
        if close := getattr(self.events, "aclose", None):
            token = _permission_continuation.set(self.continuation)
            try:
                await close()
            finally:
                _permission_continuation.reset(token)


def _rule_source(rules, decision, rule):
    for kind, text, scope, path in rules.origins:
        if kind == decision and text == rule.text:
            return {"scope": scope, "path": path}
    return {"scope": "cli", "path": ""}


def _suggest_exact_rule(tool, arguments, request, workspace):
    if not _rule_can_approve(tool, request):
        return None
    if tool.name == "bash":
        command = arguments.get("command")
        if not isinstance(command, str) or any(c in command for c in "\r\n\x00") or command.endswith(":*"):
            return None
        text = f"Bash({command})"
    elif tool.name in {"write_file", "edit_file", "append_file"}:
        path = request.get("path")
        if not isinstance(path, str) or not path or any(c in path for c in "*?[]()\r\n\x00"):
            return None
        text = f"{tool.name}({Path(path).resolve().as_posix()})"
    else:
        return None
    try:
        parsed = parse_tool_rules((text,))
    except ValueError:
        return None
    return text if len(parsed) == 1 and matching_tool_rule(tool, arguments, workspace, parsed) else None


async def approve_permission_rule(request) -> bool:
    rules = invocation_tool_rules.get()
    suggested = request.get("suggested_rule")
    if (rules is None or rules.save_rule is None or request.get("persist_rule_supported") is not True
            or not isinstance(suggested, str) or request.get("scope") == "tool_rule"):
        return False
    return await rules.save_rule(suggested, request.get("_rule_generation", -1))


@dataclass(frozen=True, slots=True)
class PermissionChainCompleted:
    """The final result and last decision for one permission continuation."""

    result: ToolResult
    policy_decision: dict[str, Any] | None
    feedback: tuple[str, ...] = ()


async def invoke_tool_once(
    tool: Tool,
    arguments: dict[str, Any],
    context: ToolInvocationContext | None = None,
    *,
    approved_permission_request: dict[str, Any] | None = None,
    on_invoke: Callable[[], None] | None = None,
    admission_check: Callable[[], str | None] | None = None,
) -> ToolResult:
    """Bind only this retry's grants, excluding nested and unrelated calls."""
    continuation = _permission_continuation.get()
    if continuation is not None and (continuation.tool is not tool
                                     or continuation.request is not approved_permission_request):
        continuation = None
    token = _permission_continuation.set(None)
    ask_token = _rule_ask_approval.set(continuation.ask_approval if continuation else None)
    bash_token = rule_bash_approval.set(continuation.bash_approval if continuation else None)
    try:
        with bind_invocation_permission_grants(continuation.grants if continuation else ()):
            return await _invoke_tool_once(
                tool, arguments, context, approved_permission_request=approved_permission_request,
                on_invoke=on_invoke, admission_check=admission_check,
            )
    finally:
        rule_bash_approval.reset(bash_token)
        _rule_ask_approval.reset(ask_token)
        _permission_continuation.reset(token)


def tool_result_was_executed(result: ToolResult) -> bool:
    """Classify returned native refusals separately from actual execution results."""
    return not result.permission_request and not result._invocation_rejected and (
        (result.raw_output or {}).get("code") not in {"INVALID_TOOL_SCHEMA", "INVALID_TOOL_ARGUMENTS"}
    )


async def _invoke_tool_once(
    tool: Tool,
    arguments: dict[str, Any],
    context: ToolInvocationContext | None = None,
    *,
    approved_permission_request: dict[str, Any] | None = None,
    on_invoke: Callable[[], None] | None = None,
    admission_check: Callable[[], str | None] | None = None,
) -> ToolResult:
    """Invoke the validated tool interface once, preserving legacy overrides."""
    context = context or ToolInvocationContext()
    if isinstance(tool, Tool):
        arguments = tool.normalize_arguments(arguments)
    from ...invocation_capabilities import current_invocation_capabilities
    from ...project_mcp import ProjectMCPError, current_project_mcp

    owner = current_project_mcp()
    if owner is not None and getattr(tool, "mcp_tool_id", None) is not None:
        try:
            owner.require_tool_binding(tool)
        except ProjectMCPError as error:
            result = ToolResult(success=False, error=f"{error.code}: {error}")
            result._invocation_rejected = True
            context.budget_charge.release_unexecuted()
            return result

    capability_error = current_invocation_capabilities().check_invocation(tool, arguments)
    if capability_error is not None:
        result = ToolResult(success=False, error=capability_error)
        result._invocation_rejected = True
        context.budget_charge.release_unexecuted()
        return result
    rules = invocation_tool_rules.get()
    asked = None
    ask_approved = _rule_ask_approval.get() == _call_key(tool, arguments, context.parent_tool_call_id)
    if rules is not None:
        if rules.error:
            result = ToolResult(success=False, error=f"INVALID_PERMISSION_RULES: {rules.error}")
            result._invocation_rejected = True
            context.budget_charge.release_unexecuted()
            return result
        denied = matching_denied_tool_rule(tool, arguments, rules.workspace, rules.denied)
        if denied is not None:
            result = ToolResult(
                success=False, error=f"Tool call denied by --disallowedTools: {denied.text}",
            )
            result._invocation_rejected = True
            context.budget_charge.release_unexecuted()
            return result
        asked = matching_denied_tool_rule(tool, arguments, rules.workspace, rules.asked)
    for gate in context.capability_gates:
        check = getattr(gate, "check_invocation", None)
        if check is None:
            continue
        try:
            issue = await check(tool.name, arguments)
        except Exception as exc:
            result = ToolResult(success=False, error=f"CAPABILITY_CHECK_FAILED: {exc}")
        else:
            if issue is None:
                continue
            result = ToolResult(success=False, error=f"{issue.code}: {issue.message}")
        result._invocation_rejected = True
        context.budget_charge.release_unexecuted()
        return result
    guard = context.chat_references
    allowed_deletions = frozenset()
    if guard is not None:
        try:
            issues = validate_tool_arguments(tool.parameters, arguments)
        except ToolSchemaValidationError:
            return tool._invalid_schema_result()
        if issues:
            return tool._invalid_arguments_result(issues)
        # 非 BashTool 的内置工具不走 shell 命令解析。
        posix = tool.command_is_posix if isinstance(tool, BashTool) else True
        denied, allowed_deletions = await guard.acheck(
            tool.name, arguments, approved_permission_request, posix=posix,
        )
        if denied is not None:
            denied._invocation_rejected = True
            context.budget_charge.release_unexecuted()
            return denied
    ledgers = current_budgets()
    if getattr(tool, "name", "") == "sub_agent" and (ledgers or context.child_budgets):
        if not (getattr(tool, "supports_delegated_budget", False) and (
            isinstance(tool, EventEmittingTool) or getattr(tool, "uses_invocation_context", False)
        )):
            return ToolResult(success=False, error="DELEGATED_BUDGET_UNSUPPORTED: sub_agent must honor invocation context budgets")
        if any(ledger.used >= ledger.limit for ledger in context.child_budgets):
            return ToolResult(success=False, error="DELEGATED_BUDGET_EXHAUSTED: no child execution quota remains")
    if ledgers:
        try:
            issues = validate_tool_arguments(tool.parameters, arguments)
        except ToolSchemaValidationError:
            return tool._invalid_schema_result()
        if issues:
            return tool._invalid_arguments_result(issues)
        if not context.budget_charge.reserve(ledgers):
            return ToolResult(success=False, error="DELEGATED_BUDGET_EXHAUSTED: ancestor execution quota exhausted")
    if tool_cancellation_requested():
        context.budget_charge.release_unexecuted()
        return ToolResult(success=False, error="Tool execution cancelled before invocation.")
    if admission_check is not None:
        error = admission_check()
        if error:
            context.budget_charge.release_unexecuted()
            return ToolResult(success=False, error=error)
    if asked is not None and not ask_approved:
        if isinstance(tool, Tool):
            try:
                issues = validate_tool_arguments(tool.parameters, arguments)
            except ToolSchemaValidationError:
                rejected = tool._invalid_schema_result()
            else:
                rejected = tool._invalid_arguments_result(issues) if issues else None
            if rejected is not None:
                rejected._invocation_rejected = True
                context.budget_charge.release_unexecuted()
                return rejected
        reason = f"Explicit ask rule requires one-call approval: {asked.text}"
        request = {"type": "permission_request", "scope": "tool_rule", "requested_scope": "ask",
                   "reason": reason, "tool_name": tool.name, "tool_call_id": context.parent_tool_call_id,
                   "command": str(arguments.get("command") or ""), "path": str(arguments.get("path") or ""),
                   "temporary_supported": True, "persistent_supported": False,
                   "persist_rule_supported": False, "matched_rule": asked.text,
                   "rule_source": _rule_source(rules, "ask", asked)}
        context.budget_charge.release_unexecuted()
        return ToolResult(success=False, error=f"TOOL_RULE_ASK_REQUIRES_APPROVAL: {reason}", permission_request=request)
    try:
        if approved_permission_request is not None:
            _approve_tool_permission(tool, approved_permission_request)
    except BaseException:
        context.budget_charge.release_unexecuted()
        raise
    try:
        with bind_chat_references(guard, allowed_deletions):
            if isinstance(tool, EventEmittingTool) or getattr(tool, "uses_invocation_context", False):
                result = await tool.invoke(arguments, context=context)
            else:
                result = await tool.invoke(arguments)
    except (asyncio.CancelledError, SessionLogDurabilityError):
        raise
    except (ToolInvocationRejected, ToolSchemaValidationError):
        context.budget_charge.release_unexecuted()
        raise
    except Exception:
        if on_invoke is not None:
            try:
                on_invoke()
            except BaseException as callback_error:
                _log.warning("tool/execution_receipt_failed tool=%s error=%s",
                             getattr(tool, "name", type(tool).__name__), callback_error)
        raise
    if on_invoke is not None and tool_result_was_executed(result):
        on_invoke()
    if guard is not None and allowed_deletions:
        await run_session_write(getattr(guard, "log", None), guard.deleted, allowed_deletions)
    if result.permission_request or result._invocation_rejected:
        context.budget_charge.release_unexecuted()
    permission_request = result.permission_request
    if rules is not None and permission_request:
        suggested = _suggest_exact_rule(tool, arguments, permission_request, rules.workspace) if asked is None else None
        if rules.save_rule is not None or asked is not None:
            permission_request["persist_rule_supported"] = bool(suggested and rules.save_rule)
        if suggested and rules.save_rule:
            permission_request.update(suggested_rule=suggested, _rule_generation=rules.generation)
        if asked is not None:
            permission_request.update(matched_rule=asked.text, rule_source=_rule_source(rules, "ask", asked))
    if (
        rules is not None and permission_request
        and (approved_permission_request is None or approved_permission_request.get("scope") == "tool_rule")
        and _rule_can_approve(tool, permission_request)
        and (ask_approved or (asked is None
                             and matching_tool_rule(tool, arguments, rules.workspace, rules.allowed) is not None))
    ):
        # 只重试尚未执行的请求，重新经过调用门禁和取消检查。
        token = rule_bash_approval.set((tool, permission_request)) if (
            permission_request.get("scope") == "safety"
        ) else None
        try:
            return await _invoke_tool_once(
                tool, arguments, context, approved_permission_request=permission_request,
                on_invoke=on_invoke, admission_check=admission_check,
            )
        finally:
            if token is not None:
                rule_bash_approval.reset(token)
    return result


def _rule_can_approve(tool: Tool, request: dict[str, Any]) -> bool:
    if request.get("temporary_supported") is False:
        return False
    scope = request.get("scope")
    if scope == "safety":
        return (
            getattr(tool, "supports_rule_bash_approval", False)
            and request.get("requested_scope") == "dangerous_command"
        )
    return scope in {"workspace_edit", "external_app", "skillhub"} and callable(
        getattr(tool, "approve_permission_request", None)
    )


async def stream_tool_invocation(
    tool: Tool,
    arguments: dict[str, Any],
    *,
    invocation_context: ToolInvocationContext | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    passthrough_exceptions: tuple[type[BaseException], ...] = (),
    approved_permission_request: dict[str, Any] | None = None,
    on_invoke: Callable[[], None] | None = None,
) -> AsyncIterator[ToolEngineRecord]:
    """Schedule one standalone attempt with an owned progress queue."""
    # Local import keeps the scheduler -> invoke_tool_once dependency acyclic.
    from .scheduler import ToolEngine, ToolInvocationRequest

    # Legacy standalone adapters can provide an invoke-only tool object.
    tool_name = getattr(tool, "name", type(tool).__name__)
    scheduler = ToolEngine(
        tools={tool_name: tool},
        is_cancelled=is_cancelled or current_tool_cancel_checker() or (lambda: False),
        activity_interval_seconds=15.0,
        event_poll_interval_seconds=0.1,
        cancel_grace_seconds=2.0,
        max_parallel_tools=1,
        batch_timeout_seconds=None,
        web_search_concurrency=1,
        web_search_tool_name="web_search",
        passthrough_exceptions=passthrough_exceptions,
    )
    request = ToolInvocationRequest(
        call_id=(
            invocation_context.parent_tool_call_id
            if invocation_context is not None else ""
        ),
        tool_name=tool_name,
        arguments=arguments,
        invocation_context=invocation_context,
        approved_permission_request=approved_permission_request,
        on_invoke=on_invoke,
    )
    async with aclosing(scheduler.invoke_serial(request)) as records:
        async for record in records:
            yield record


def _permission_event_kwargs(permission_request: dict[str, Any]) -> dict[str, Any]:
    """Normalize a tool permission_request dict for PermissionRequestEvent."""
    temporary_supported = permission_request.get("temporary_supported")
    persistent_supported = permission_request.get("persistent_supported")
    return {
        "scope": str(permission_request.get("scope") or ""),
        "requested_scope": str(permission_request.get("requested_scope") or ""),
        "reason": str(permission_request.get("reason") or ""),
        "path": str(permission_request.get("path") or ""),
        "temporary_supported": (
            True if temporary_supported is None else bool(temporary_supported)
        ),
        "persistent_supported": (
            True if persistent_supported is None else bool(persistent_supported)
        ),
        "persistent_label": str(permission_request.get("persistent_label") or ""),
        "command": str(permission_request.get("command") or ""),
        "risk": str(permission_request.get("risk") or ""),
        **{key: permission_request[key] for key in ("operation", "diff", "rule_source", "matched_rule",
                                                   "persist_rule_supported", "suggested_rule") if key in permission_request},
    }


def _approve_tool_permission(tool: Tool, permission_request: dict[str, Any]) -> None:
    """Let a tool consume one-shot approval state before core retries it."""
    if permission_request.get("scope") == "tool_rule":
        return
    rule_approval = rule_bash_approval.get()
    if rule_approval is not None and rule_approval[0] is tool and rule_approval[1] is permission_request:
        # 本次调用已持有规则批准，无需写入 Bash 实例的共享批准集合。
        return
    approver = getattr(tool, "approve_permission_request", None)
    if not callable(approver):
        return
    try:
        approver(permission_request)
    except SessionLogDurabilityError:
        raise
    except Exception as exc:
        _log.warning(
            "tool/permission_approval_hook_failed tool=%s error=%s",
            getattr(tool, "name", type(tool).__name__),
            exc,
        )


def _reject_tool_permission(tool: Tool | None, permission_request: dict[str, Any]) -> None:
    reject = getattr(tool, "reject_permission_request", None)
    if not callable(reject):
        return
    try:
        reject(permission_request)
    except SessionLogDurabilityError:
        raise
    except Exception as exc:
        _log.warning(
            "tool/permission_rejection_hook_failed tool=%s error=%s",
            getattr(tool, "name", type(tool).__name__),
            exc,
        )


def _policy_decision_payload(
    *,
    tool_name: str,
    permission_request: dict[str, Any],
    decision: str,
    retry_count: int = 0,
    error: str = "",
) -> dict[str, Any]:
    """Build a host-facing policy decision payload for a permission request."""
    payload = {
        "type": "policy_decision",
        "tool_name": tool_name,
        "decision": decision,
        "retry_count": retry_count,
        **_permission_event_kwargs(permission_request),
    }
    if error:
        payload["error"] = error
    return payload


async def stream_tool_permission_chain(
    *,
    result: ToolResult,
    permission_negotiator: Any,
    tool_name: str,
    tool: Tool | None,
    arguments: dict[str, Any],
    retry_offer_error: Callable[[], str | None],
    retry_records: Callable[[dict[str, Any]], AsyncIterator[ToolEngineRecord]] | None = None,
    on_retry: Callable[[ToolResult], None] | None = None,
    notify_permission: Callable[[dict[str, Any]], Awaitable[Any]] | None = None,
) -> AsyncIterator[ToolEngineRecord | PermissionChainCompleted]:
    """Negotiate distinct permission gates until the tool can execute.

    One invocation can legitimately cross more than one independent gate, for
    example a dangerous command that also targets an out-of-workspace path.
    Repeated identical requests are stopped rather than prompting forever when
    a tool or negotiator failed to apply an approved grant.
    """
    from .scheduler import ToolEngineActivity, ToolEngineProgress, ToolInvocationCompleted

    policy_decision: dict[str, Any] | None = None
    retry_count = 0
    seen_requests: set[str] = set()
    feedback: list[str] = []
    ask_approval = None
    bash_approval = None
    grants: tuple[InvocationPermissionGrant, ...] = ()

    while (
        permission_negotiator is not None
        and not result.success
        and result.permission_request
    ):
        permission_request = result.permission_request
        request_key = json.dumps(
            permission_request,
            sort_keys=True,
            ensure_ascii=True,
            default=str,
        )
        if request_key in seen_requests:
            policy_decision = _policy_decision_payload(
                tool_name=tool_name,
                permission_request=permission_request,
                decision="error",
                retry_count=retry_count,
                error="Permission request repeated after approval",
            )
            _log.warning(
                "permission/repeated_after_approval tool=%s retry_count=%d",
                tool_name,
                retry_count,
            )
            break
        if retry_count >= MAX_TOOL_PERMISSION_RETRIES:
            policy_decision = _policy_decision_payload(
                tool_name=tool_name,
                permission_request=permission_request,
                decision="error",
                retry_count=retry_count,
                error="Permission retry limit reached",
            )
            _log.warning(
                "permission/retry_limit tool=%s retry_count=%d",
                tool_name,
                retry_count,
            )
            break

        seen_requests.add(request_key)
        policy_decision = _policy_decision_payload(
            tool_name=tool_name,
            permission_request=permission_request,
            decision="requested",
            retry_count=retry_count,
        )
        try:
            grant = permission_request_grant(permission_request)
            rules = invocation_tool_rules.get()
            notifier = notify_permission if notify_permission is not None else (
                rules.notify_permission if rules is not None else None
            )
            if notifier is not None:
                await notifier(permission_request)
            token = _permission_origin.set((permission_request, tool_name, tool))
            try:
                granted = await permission_negotiator.negotiate(permission_request)
            finally:
                _permission_origin.reset(token)
            if isinstance(granted, PermissionDecision):
                if granted.feedback and granted.feedback.strip():
                    feedback.append(granted.feedback)
                granted = granted.allowed
        except SessionLogDurabilityError:
            raise
        except Exception as exc:
            policy_decision = _policy_decision_payload(
                tool_name=tool_name,
                permission_request=permission_request,
                decision="error",
                retry_count=retry_count,
                error=str(exc),
            )
            _log.warning(
                "permission/negotiator_error tool=%s error=%s",
                tool_name,
                exc,
            )
            break

        if not granted:
            _reject_tool_permission(tool, permission_request)
            policy_decision = _policy_decision_payload(
                tool_name=tool_name,
                permission_request=permission_request,
                decision="denied",
                retry_count=retry_count,
            )
            break

        retry_count += 1
        if grant is not None:
            grants = (*grants, grant)
        if (permission_request.get("scope") == "safety"
                and getattr(tool, "supports_rule_bash_approval", False)):
            bash_approval = (tool, permission_request)
        if permission_request.get("scope") == "tool_rule":
            normalized = tool.normalize_arguments(arguments) if isinstance(tool, Tool) else arguments
            ask_approval = _call_key(tool, normalized, str(permission_request.get("tool_call_id") or ""))
        policy_decision = _policy_decision_payload(
            tool_name=tool_name,
            permission_request=permission_request,
            decision="approved",
            retry_count=retry_count,
        )
        offer_error = retry_offer_error()
        if offer_error is not None:
            result = ToolResult(success=False, content="", error=offer_error)
        elif tool is None:
            result = ToolResult(
                success=False,
                content="",
                error=f"Unknown tool: {tool_name}",
            )
        else:
            records = (
                retry_records(permission_request)
                if retry_records is not None
                else stream_tool_invocation(
                    tool, arguments, approved_permission_request=permission_request,
                )
            )
            records = _ApprovedPermissionEvents(records, _PermissionContinuation(
                tool, permission_request, grants, ask_approval, bash_approval,
            ))
            async with aclosing(records):
                async for record in records:
                    if isinstance(record, (ToolEngineProgress, ToolEngineActivity)):
                        yield record
                    elif isinstance(record, ToolInvocationCompleted):
                        result = record.result
        if on_retry is not None:
            on_retry(result)

    yield PermissionChainCompleted(result=result, policy_decision=policy_decision, feedback=tuple(feedback))


async def _negotiate_tool_permission_chain(
    *,
    result: ToolResult,
    permission_negotiator: Any,
    tool_name: str,
    tool: Tool | None,
    arguments: dict[str, Any],
    retry_offer_error: Callable[[], str | None],
    on_retry: Callable[[ToolResult], None] | None = None,
) -> tuple[ToolResult, dict[str, Any] | None]:
    """Compatibility adapter for callers that only consume the final tuple."""
    async with aclosing(stream_tool_permission_chain(
        result=result,
        permission_negotiator=permission_negotiator,
        tool_name=tool_name,
        tool=tool,
        arguments=arguments,
        retry_offer_error=retry_offer_error,
        on_retry=on_retry,
    )) as records:
        async for record in records:
            if isinstance(record, PermissionChainCompleted):
                return record.result, record.policy_decision
    raise RuntimeError("Permission chain ended without a final result")
