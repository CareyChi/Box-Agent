"""
Box Agent - Interactive Runtime Example

Usage:
    box-agent [--workspace DIR] [--task TASK]

Examples:
    box-agent                              # Use current directory as workspace (interactive mode)
    box-agent --workspace /path/to/dir     # Use specific workspace directory (interactive mode)
    box-agent --task "create a file"       # Execute a task non-interactively
"""

import argparse
import asyncio
import hashlib
import json
import logging
import math
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import threading
import warnings
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping
from contextlib import ExitStack, asynccontextmanager, contextmanager, nullcontext, redirect_stdout, redirect_stderr
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from time import monotonic, perf_counter
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.styles import Style
from pydantic import ValidationError
import yaml

from box_agent import LLMClient, __version__, cli_notify, cli_panels, cli_transcript, cli_trust
from box_agent.agent_session import AgentSession
from box_agent.agent_service import AgentService
from box_agent.api import RunRequest, UserInput
from box_agent.session_context import HostBindings, SessionOptions
from box_agent.tools.tool_rules import parse_tool_rules, tool_is_hidden
from box_agent.cli_renderer import render_agent_events, visible_command
from box_agent.agent_runtime import (
    build_agent,
    build_llm_client,
    build_memory_extractor,
    build_memory_manager,
    build_permission_engine,
)
from box_agent.cli_renderer import Colors
from box_agent.cli_panels import UsageAccumulator
from box_agent.agent import (
    Agent,
    GoalState,
    goal_autopilot_prompt,
    goal_autopilot_progress_signature,
    goal_payload,
    goal_state_from_payload,
    should_continue_goal_autopilot,
)
from box_agent.config import AgentConfig, Config, dump_terminal_config
from box_agent.memory import memory_user_turn, uses_local_memory
from box_agent.events import ContentEvent, DoneEvent, StopReason
from box_agent.runtime import invoke_tool_with_permissions
from box_agent.goal_runtime import (
    GoalAutopilotController,
)
from box_agent.turn_runtime import sync_skill_cache_fingerprint_context
from box_agent.llm.model_routing import resolve_model_client
from box_agent.llm.task_budgets import SMALL_TASK_MAX_OUTPUT_TOKENS
from box_agent.schema import LLMProvider, Message, TokenUsage
from box_agent.session_trace import SessionTraceWriter, traced_session_turn
from box_agent.payload_privacy import DiagnosticFormatter, private_payload_scope
from box_agent.tools.base import Tool
from box_agent.tools.browser_runtime_scope import set_browser_session_key
from box_agent.tools.jupyter_tool import JupyterSandboxTool, SandboxStatusTool
from box_agent.tools.mcp_loader import cleanup_mcp_connections, quiet_mcp_output
from box_agent.tools.skill_preload import (
    resolve_explicit_skill_invocation,
)
from box_agent.tools.setup import (
    add_workspace_tools,
    await_mcp_tools,
    build_file_delivery_prompt,
    build_image_generation_prompt,
    build_sandbox_info_prompt,
    initialize_base_tools,
    render_system_prompt_template,
)
from box_agent.tools.runtime import (
    DEFAULT_NODE_VERSION,
    NodeRuntimeInstallError,
    NodeRuntimeManager,
    build_skill_runtime_context,
    build_skill_runtime_prompt,
    resolve_cli_shell_python,
)
from box_agent.tools.skill_execution_env import (
    bind_user_source_text,
    build_skill_execution_env,
    managed_node_modules_dir,
    managed_playwright_module,
)
from box_agent.tools.skill_scratch import acleanup_skill_scratch_dir
from box_agent.trace_viewer import launch_trace_viewer
from box_agent.utils import calculate_display_width, truncate_with_ellipsis
from box_agent.project_context import (
    PROJECT_WORKSPACE_MODE_PROMPT,
    append_prompt_segment,
    build_project_startup_context_prompt,
    compose_prompt_segments,
)
from box_agent.workspace_registry import WorkspaceRegistry, WorkspaceRegistryError
from box_agent.session_log import SessionLog, default_session_root, run_session_io

from box_agent.user_paths import box_agent_home, state_path

if TYPE_CHECKING:
    from box_agent.cli_commands import FreshConversation, PendingTerminalState


_CLI_PROBE_MAX_OUTPUT_TOKENS = SMALL_TASK_MAX_OUTPUT_TOKENS


def run_setup_wizard(config_path: Path) -> Path | None:
    """Interactive first-run setup wizard.

    Prompts the user to choose a provider and enter API credentials,
    then returns the configuration it actually saved.

    Returns:
        The selected configuration path, or None if cancelled.
    """
    print(f"\n{Colors.BOLD}{Colors.BRIGHT_CYAN}╔{'═' * 48}╗{Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.BRIGHT_CYAN}║  🚀 Box Agent - First Run Setup               ║{Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.BRIGHT_CYAN}╚{'═' * 48}╝{Colors.RESET}")
    print()

    # Step 1: Choose provider
    print(f"{Colors.BRIGHT_YELLOW}[1/4] Choose LLM provider:{Colors.RESET}")
    print(f"  {Colors.BRIGHT_GREEN}1){Colors.RESET} 商汤小浣熊 — 使用本机 Office 已登录的鉴权（默认）")
    print(f"  {Colors.BRIGHT_GREEN}2){Colors.RESET} Anthropic-compatible (Anthropic, etc.)")
    print(f"  {Colors.BRIGHT_GREEN}3){Colors.RESET} OpenAI-compatible (OpenAI, DeepSeek, SiliconFlow, etc.)")
    print()

    while True:
        try:
            choice = input(f"{Colors.BRIGHT_CYAN}Enter choice [1] (1/2/3): {Colors.RESET}").strip() or "1"
        except (KeyboardInterrupt, EOFError):
            print(f"\n{Colors.YELLOW}Setup cancelled.{Colors.RESET}\n")
            return None
        if choice == "1":
            from box_agent.terminal_auth import load_login_config, login_office_default
            try:
                result = login_office_default(load_login_config(config_path), config_path=config_path)
            except (ValueError, OSError, RuntimeError) as exc:
                print(f"{Colors.YELLOW}未能读取小浣熊登录信息：{exc}\n请先在本机 Office 小浣熊登录，或选择其他 API 提供商。{Colors.RESET}")
                continue
            print(f"{Colors.GREEN}已绑定本机小浣熊登录信息：{result.get('auth_file', 'Office auth.json')}{Colors.RESET}")
            return Path(result["config_path"])
        if choice in ("2", "3"):
            break
        print(f"{Colors.RED}  Please enter 1, 2 or 3{Colors.RESET}")

    provider = "anthropic" if choice == "2" else "openai"

    # Step 2: API Base URL with sensible defaults
    if provider == "anthropic":
        default_base = "https://api.anthropic.com"
        examples = (
            f"  {Colors.DIM}Anthropic : https://api.anthropic.com{Colors.RESET}"
        )
        default_model = "claude-sonnet-4-20250514"
    else:
        default_base = "https://api.openai.com/v1"
        examples = (
            f"  {Colors.DIM}OpenAI      : https://api.openai.com/v1{Colors.RESET}\n"
            f"  {Colors.DIM}DeepSeek    : https://api.deepseek.com{Colors.RESET}\n"
            f"  {Colors.DIM}SiliconFlow : https://api.siliconflow.cn/v1{Colors.RESET}"
        )
        default_model = "gpt-4o"

    print(f"\n{Colors.BRIGHT_YELLOW}[2/4] API Base URL:{Colors.RESET}")
    print(examples)
    print()
    try:
        api_base = input(f"{Colors.BRIGHT_CYAN}API Base URL [{default_base}]: {Colors.RESET}").strip()
    except (KeyboardInterrupt, EOFError):
        print(f"\n{Colors.YELLOW}Setup cancelled.{Colors.RESET}\n")
        return None
    if not api_base:
        api_base = default_base

    # Step 3: Model
    print(f"\n{Colors.BRIGHT_YELLOW}[3/4] Model:{Colors.RESET}")
    try:
        model = input(f"{Colors.BRIGHT_CYAN}Model [{default_model}]: {Colors.RESET}").strip()
    except (KeyboardInterrupt, EOFError):
        print(f"\n{Colors.YELLOW}Setup cancelled.{Colors.RESET}\n")
        return None
    if not model:
        model = default_model

    # Step 4: API Key
    print(f"\n{Colors.BRIGHT_YELLOW}[4/4] API Key:{Colors.RESET}")
    try:
        api_key = input(f"{Colors.BRIGHT_CYAN}API Key: {Colors.RESET}").strip()
    except (KeyboardInterrupt, EOFError):
        print(f"\n{Colors.YELLOW}Setup cancelled.{Colors.RESET}\n")
        return None
    if not api_key:
        print(f"{Colors.RED}  API key cannot be empty.{Colors.RESET}\n")
        return None

    # Write config
    with open(config_path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    data["api_key"] = api_key
    data["api_base"] = api_base
    data["provider"] = provider
    data["model"] = model

    with open(config_path, "w", encoding="utf-8") as f:
        f.write(dump_terminal_config(data))

    print(f"\n{Colors.GREEN}✅ Configuration saved to: {config_path}{Colors.RESET}")
    print(f"{Colors.DIM}   provider: {provider}, api_base: {api_base}{Colors.RESET}")
    print()
    return config_path


MAIN_LLM_KEYS = {
    "api_key",
    "api_base",
    "model",
    "provider",
    "auth_file",
    "context_window",
    "max_output_tokens",
    "max_request_body_bytes",
    "timeout",
    "reasoning_effort_when_disabled",
}

AGENT_KEYS = frozenset(AgentConfig.model_fields)

SECRET_KEY_NAMES = {"api_key"}


def _mask_secret(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    if not value:
        return ""
    if len(value) <= 8:
        return "****"
    return f"{value[:4]}****{value[-4:]}"


def _is_secret_path(parts: list[str]) -> bool:
    return bool(parts) and parts[-1] in SECRET_KEY_NAMES


def _config_display_value(value: Any, parts: list[str]) -> Any:
    """Redact secrets even when setting their containing configuration object."""
    if isinstance(value, dict):
        return {key: _config_display_value(item, [*parts, key]) for key, item in value.items()}
    normalized = parts[1:] if parts[:1] == ["agent"] else parts
    if normalized[:2] == ["memory_external", "headers"]:
        return "****" if value else value
    if normalized[:1] == ["memory_desktop"]:
        return "****" if value else value
    return _mask_secret(value) if _is_secret_path(parts) else value


@contextmanager
def _cli_traced_turn(writer: SessionTraceWriter, *, content: str, desktop: bool):
    """Use private diagnostic streams for desktop turns."""
    with private_payload_scope(desktop), traced_session_turn(writer, content=content) as turn:
        yield turn


def _config_error_details(error: Exception) -> str:
    """Keep validation context without echoing secret inputs or YAML excerpts."""
    if isinstance(error, ValidationError):
        return "; ".join(
            f"{'.'.join(map(str, item['loc']))}: {item['msg']}"
            for item in error.errors(include_input=False, include_context=False, include_url=False)
        )
    if isinstance(error, yaml.YAMLError):
        return f"{type(error).__name__}: invalid configuration YAML"
    return f"{type(error).__name__}: invalid configuration value"


def _normalize_config_path(key: str) -> list[str]:
    """Map user-facing dotted keys to the YAML layout consumed by Config."""
    parts = [part for part in key.strip().split(".") if part]
    if not parts:
        raise ValueError("Config key cannot be empty")

    if parts[0] == "image_context":
        return ["agent", *parts]
    if parts[:2] == ["agent", "image_context"]:
        return parts
    if parts[0] == "llm" and len(parts) >= 2:
        if parts[1] == "retry":
            return ["retry", *parts[2:]]
        if parts[1] in MAIN_LLM_KEYS:
            return [parts[1], *parts[2:]]
    if parts[0] == "agent" and len(parts) >= 2 and parts[1] in AGENT_KEYS:
        return [parts[1], *parts[2:]]
    return parts


def _normalize_display_path(key: str) -> list[str]:
    """Map user-facing dotted keys to the expanded config summary layout."""
    parts = [part for part in key.strip().split(".") if part]
    if not parts:
        raise ValueError("Config key cannot be empty")

    if parts[0] in MAIN_LLM_KEYS:
        return ["llm", *parts]
    if parts[0] == "retry":
        return ["llm", *parts]
    if parts[0] in AGENT_KEYS:
        return ["agent", *parts]
    return parts


def _get_nested(data: dict[str, Any], parts: list[str]) -> Any:
    current: Any = data
    for part in parts:
        if not isinstance(current, dict) or part not in current:
            raise KeyError(".".join(parts))
        current = current[part]
    return current


def _set_nested(data: dict[str, Any], parts: list[str], value: Any) -> None:
    current: dict[str, Any] = data
    for part in parts[:-1]:
        child = current.get(part)
        if child is None:
            child = {}
            current[part] = child
        if not isinstance(child, dict):
            raise ValueError(f"Cannot set {'.'.join(parts)} because {part} is not a mapping")
        current = child
    current[parts[-1]] = value


def _parse_config_value(raw: str) -> Any:
    if raw == "":
        return ""
    return yaml.safe_load(raw)


def _load_config_yaml(config_path: Path) -> dict[str, Any]:
    with open(config_path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError("Configuration root must be a YAML mapping")
    return data


def _config_summary(config: Config, config_path: Path, show_secrets: bool = False) -> dict[str, Any]:
    api_key = config.llm.api_key if show_secrets else _mask_secret(config.llm.api_key)
    lite_api_key = config.lite_llm.api_key if show_secrets else _mask_secret(config.lite_llm.api_key)
    image_api_key = config.image_generation.api_key if show_secrets else _mask_secret(config.image_generation.api_key)
    return {
        "config_file": str(config_path),
        "llm": {
            "provider": config.llm.provider,
            "api_base": config.llm.api_base,
            "model": config.llm.model,
            "image_input": config.llm.image_input,
            "api_key": api_key,
            "auth_file": config.llm.auth_file,
            "context_window": config.llm.context_window,
            "max_output_tokens": config.llm.max_output_tokens,
            "max_request_body_bytes": config.llm.max_request_body_bytes,
            "timeout": config.llm.timeout,
            "reasoning_effort_when_disabled": config.llm.reasoning_effort_when_disabled,
            "retry": {
                "enabled": config.llm.retry.enabled,
                "max_retries": config.llm.retry.max_retries,
                "initial_delay": config.llm.retry.initial_delay,
                "max_delay": config.llm.retry.max_delay,
                "exponential_base": config.llm.retry.exponential_base,
            },
        },
        "lite_llm": {
            "enabled": getattr(config.lite_llm, "_present", False),
            "provider": config.lite_llm.provider,
            "api_base": config.lite_llm.api_base,
            "model": config.lite_llm.model,
            "api_key": lite_api_key,
            "auth_file": config.lite_llm.auth_file,
            "max_output_tokens": config.lite_llm.max_output_tokens,
            "max_request_body_bytes": config.lite_llm.max_request_body_bytes,
            "timeout": config.lite_llm.timeout,
            "reasoning_effort_when_disabled": config.lite_llm.reasoning_effort_when_disabled,
        },
        "image_generation": {
            "configured": bool(config.image_generation.endpoint),
            "endpoint": config.image_generation.endpoint,
            "model": config.image_generation.model,
            "api_key": image_api_key,
            "auth_file": config.image_generation.auth_file,
            "timeout": config.image_generation.timeout,
            "max_dimension": config.image_generation.max_dimension,
        },
        "tool_limits": config.tool_limits.model_dump(),
        "agent": {
            "max_steps": config.agent.max_steps,
            "workspace_dir": config.agent.workspace_dir,
            "max_parallel_tools": config.agent.max_parallel_tools,
            "parallel_tool_timeout_seconds": config.agent.parallel_tool_timeout_seconds,
            "provider_stale_seconds": config.agent.provider_stale_seconds,
            "sub_agent_batch_synthesis_timeout_seconds": (
                config.agent.sub_agent_batch_synthesis_timeout_seconds
            ),
            "goal_autopilot_enabled": config.agent.goal_autopilot_enabled,
            "goal_autopilot_max_turns": config.agent.goal_autopilot_max_turns,
            "goal_autopilot_max_seconds": config.agent.goal_autopilot_max_seconds,
            "goal_autopilot_no_progress_turns": config.agent.goal_autopilot_no_progress_turns,
            "context_resource_dedup_enabled": (
                config.agent.context_resource_dedup_enabled
            ),
            "enable_memory": config.agent.enable_memory,
            "image_context": config.agent.image_context.model_dump(),
            "memory_dir": config.agent.memory_dir,
            "enable_memory_extraction": config.agent.enable_memory_extraction,
            "memory_maintainer_enabled": config.agent.memory_maintainer_enabled,
            "memory_promotion_proposal_enabled": config.agent.memory_promotion_proposal_enabled,
        },
        "tools": {
            "enable_file_tools": config.tools.enable_file_tools,
            "enable_bash": config.tools.enable_bash,
            "enable_todo": config.tools.enable_todo,
            "enable_plan": config.tools.enable_plan,
            "enable_sub_agent": config.tools.enable_sub_agent,
            "bash_default_timeout_seconds": config.tools.bash_default_timeout_seconds,
            "bash_max_timeout_seconds": config.tools.bash_max_timeout_seconds,
            "allow_full_access": config.tools.allow_full_access,
            "permission_mode": config.tools.permission_mode or "default",
            "enable_skills": config.tools.enable_skills,
            "skills_dir": config.tools.skills_dir,
            "enable_mcp": config.tools.enable_mcp,
            "mcp_config_path": config.tools.mcp_config_path,
            "mcp": {
                "connect_timeout": config.tools.mcp.connect_timeout,
                "execute_timeout": config.tools.mcp.execute_timeout,
                "sse_read_timeout": config.tools.mcp.sse_read_timeout,
            },
        },
        "officev3": {
            "configured": getattr(config.officev3, "_present", False),
            "filesystem_scope": config.officev3.permissions.filesystem.scope,
            "allowed_directories": config.officev3.permissions.filesystem.allowed_directories,
            "session_workspace_root": config.officev3.paths.session_workspace_root,
            "openclaw_import": config.officev3.permissions.memory.openclaw_import,
        },
        "hooks": config.hooks.hooks,
    }


def _print_config_summary(summary: dict[str, Any]) -> None:
    print(f"{Colors.BOLD}Config file:{Colors.RESET} {summary['config_file']}\n")
    llm = summary["llm"]
    print(f"{Colors.BOLD}LLM{Colors.RESET}")
    print(f"  provider          : {llm['provider']}")
    print(f"  api_base          : {llm['api_base']}")
    print(f"  model             : {llm['model']}")
    print(f"  api_key           : {llm['api_key']}")
    print(f"  context_window    : {llm['context_window']}")
    print(f"  max_output_tokens : {llm['max_output_tokens']}")
    print(f"  timeout           : {llm['timeout']}")
    print(f"  retry.enabled     : {llm['retry']['enabled']}")

    agent = summary["agent"]
    print(f"\n{Colors.BOLD}Agent{Colors.RESET}")
    print(f"  workspace_dir     : {agent['workspace_dir']}")
    print(f"  max_steps         : {agent['max_steps']}")
    print(f"  max_parallel_tools: {agent['max_parallel_tools']}")
    print(f"  parallel_timeout  : {agent['parallel_tool_timeout_seconds']}s")
    print(f"  provider_stale    : {agent['provider_stale_seconds']}s")
    print(f"  batch_synth_timeout: {agent['sub_agent_batch_synthesis_timeout_seconds']}s")
    print(f"  goal_autopilot    : {agent['goal_autopilot_enabled']} ({agent['goal_autopilot_max_turns']} turns, {agent['goal_autopilot_max_seconds']}s, no-progress {agent['goal_autopilot_no_progress_turns']})")
    print(f"  context_resources : {agent['context_resource_dedup_enabled']}")
    print(f"  enable_memory     : {agent['enable_memory']}")

    tool_limits = summary["tool_limits"]
    print(f"\n{Colors.BOLD}Tool limits{Colors.RESET}")
    print(
        "  general/search    : "
        f"tools {tool_limits['general']['max_tool_calls']}+"
        f"{tool_limits['general']['max_delegated_tool_calls']} delegated, "
        f"summary>{tool_limits['general']['final_summary_after_calls']}, "
        f"web {tool_limits['web_search']['total_calls']}/"
        f"{tool_limits['web_search']['deep_research_total_calls']} "
        f"(batch {tool_limits['web_search']['batch_size']}, "
        f"concurrency {tool_limits['web_search']['concurrency']})"
    )
    print(
        "  sub-agent         : "
        f"{tool_limits['sub_agent']['general_max_tool_calls']} calls"
    )

    tools = summary["tools"]
    print(f"\n{Colors.BOLD}Tools{Colors.RESET}")
    print(f"  file_tools        : {tools['enable_file_tools']}")
    print(
        f"  bash              : {tools['enable_bash']} "
        f"({tools['bash_default_timeout_seconds']}s default / "
        f"{tools['bash_max_timeout_seconds']}s max)"
    )
    print(f"  todo              : {tools['enable_todo']}")
    print(f"  plan              : {tools['enable_plan']}")
    print(f"  sub_agent         : {tools['enable_sub_agent']}")
    print(f"  skills            : {tools['enable_skills']} ({tools['skills_dir']})")
    print(f"  mcp               : {tools['enable_mcp']} ({tools['mcp_config_path']})")
    print(f"  allow_full_access : {tools['allow_full_access']}")
    print(f"  permission_mode   : {tools['permission_mode']}")

    lite = summary["lite_llm"]
    image = summary["image_generation"]
    print(f"\n{Colors.BOLD}Optional Services{Colors.RESET}")
    print(f"  lite_llm          : {lite['enabled']} ({lite['provider']} {lite['model']})")
    print(f"  image_generation  : {image['configured']} ({image['model']})")


def _json_print(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def _config_exit_error(message: str, json_output: bool = False) -> int:
    if json_output:
        _json_print({"ok": False, "error": message})
    else:
        print(f"{Colors.RED}❌ {message}{Colors.RESET}")
    return 1


def get_log_directory() -> Path:
    """Get the log directory path."""
    return state_path('log')


class _QuietMemoryLogHandler(RotatingFileHandler):
    """记忆诊断只写文件，磁盘错误也不能打断终端输入或主任务。"""

    def handleError(self, record: logging.LogRecord) -> None:
        # 标准处理会向 stderr 打印堆栈；日志目录不可写时只能放弃该条记录。
        pass


@contextmanager
def _cli_stderr_logging() -> Iterator[None]:
    """Filter standalone stderr, including the root handler set up by provider SDKs."""
    handlers = [
        handler for handler in logging.root.handlers
        if type(handler) is logging.StreamHandler and handler.stream is sys.stderr
    ]
    if logging.lastResort is not None and logging.lastResort.formatter is None:
        handlers.append(logging.lastResort)
    installed = []
    try:
        for handler in handlers:
            previous = handler.formatter
            formatter = DiagnosticFormatter(delegate=previous)
            handler.setFormatter(formatter)
            installed.append((handler, previous, formatter))
        yield
    finally:
        for handler, previous, formatter in installed:
            if handler.formatter is formatter:
                handler.setFormatter(previous)


@contextmanager
def _quiet_file_logging(logger_name: str, file_prefix: str) -> Iterator[None]:
    """把可选能力的诊断日志只写入文件，结束后恢复原有设置。"""
    target_logger = logging.getLogger(logger_name)
    previous = target_logger.handlers, target_logger.level, target_logger.propagate
    handler: logging.Handler = logging.NullHandler()
    try:
        # 按进程分文件，避免多个 CLI 同时轮转同一个文件。
        log_path = state_path(f"log/{file_prefix}_{os.getpid()}.log")
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handler = _QuietMemoryLogHandler(
            log_path, maxBytes=5 * 1024 * 1024, backupCount=3,
            encoding="utf-8", delay=True,
        )
        handler.setFormatter(DiagnosticFormatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        ))
    except OSError:
        # 无法创建日志目录时保持静默，不能因可选能力阻断主任务。
        pass
    target_logger.handlers = [handler]
    target_logger.setLevel(logging.INFO)
    target_logger.propagate = False
    try:
        yield
    finally:
        target_logger.handlers, previous_level, target_logger.propagate = previous
        target_logger.setLevel(previous_level)
        try:
            handler.close()
        except OSError:
            pass


@contextmanager
def _memory_file_logging() -> Iterator[None]:
    """由 CLI 接管记忆日志，直到后台保存清理完成后恢复原有设置。"""
    with _quiet_file_logging("box_agent.memory", "memory"):
        yield


@contextmanager
def _skill_scratch_file_logging() -> Iterator[None]:
    """临时目录不可用是非致命问题：CLI 只写诊断文件，不在终端提示。"""
    with _quiet_file_logging("box_agent.tools.skill_scratch", "skill_scratch"):
        yield


@contextmanager
def _permission_file_logging() -> Iterator[None]:
    """权限对话已呈现拒绝原因；只分流内部判定明细，保留工具的其他警告。"""
    sink = logging.getLogger("box_agent.tools.permission_diagnostics")

    def route(record: logging.LogRecord) -> bool:
        if not getattr(record, "permission_diagnostic", False):
            return True
        sink.handle(record)
        return False

    with ExitStack() as stack:
        stack.enter_context(_quiet_file_logging(sink.name, "permissions"))
        for name in ("box_agent.tools.permissions", "box_agent.tools.bash_tool"):
            source = logging.getLogger(name)
            source.addFilter(route)
            stack.callback(source.removeFilter, route)
        yield


def show_log_directory(open_file_manager: bool = True) -> None:
    """Show log directory contents and optionally open file manager.

    Args:
        open_file_manager: Whether to open the system file manager
    """
    log_dir = get_log_directory()

    print(f"\n{Colors.BRIGHT_CYAN}📁 Log Directory: {log_dir}{Colors.RESET}")

    if not log_dir.exists() or not log_dir.is_dir():
        print(f"{Colors.RED}Log directory does not exist: {log_dir}{Colors.RESET}\n")
        return

    log_files = list(log_dir.glob("*.log"))

    if not log_files:
        print(f"{Colors.YELLOW}No log files found in directory.{Colors.RESET}\n")
        return

    # Sort by modification time (newest first)
    log_files.sort(key=lambda x: x.stat().st_mtime, reverse=True)

    print(f"{Colors.DIM}{'─' * 60}{Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.BRIGHT_YELLOW}Available Log Files (newest first):{Colors.RESET}")

    for i, log_file in enumerate(log_files[:10], 1):
        mtime = datetime.fromtimestamp(log_file.stat().st_mtime)
        size = log_file.stat().st_size
        size_str = f"{size:,}" if size < 1024 else f"{size / 1024:.1f}K"
        print(f"  {Colors.GREEN}{i:2d}.{Colors.RESET} {Colors.BRIGHT_WHITE}{log_file.name}{Colors.RESET}")
        print(f"      {Colors.DIM}Modified: {mtime.strftime('%Y-%m-%d %H:%M:%S')}, Size: {size_str}{Colors.RESET}")

    if len(log_files) > 10:
        print(f"  {Colors.DIM}... and {len(log_files) - 10} more files{Colors.RESET}")

    print(f"{Colors.DIM}{'─' * 60}{Colors.RESET}")

    # Open file manager
    if open_file_manager:
        _open_directory_in_file_manager(log_dir)

    print()


def _open_directory_in_file_manager(directory: Path) -> None:
    """Open directory in system file manager (cross-platform)."""
    system = platform.system()

    try:
        if system == "Windows":
            subprocess.run(["explorer", str(directory)], check=False)
        elif system == "Linux":
            subprocess.run(["xdg-open", str(directory)], check=False)
    except FileNotFoundError:
        print(f"{Colors.YELLOW}Could not open file manager. Please navigate manually.{Colors.RESET}")
    except Exception as e:
        print(f"{Colors.YELLOW}Error opening file manager: {e}{Colors.RESET}")


def read_log_file(filename: str) -> None:
    """Read and display a specific log file.

    Args:
        filename: The log filename to read
    """
    log_dir = get_log_directory()
    log_file = log_dir / filename

    if not log_file.exists() or not log_file.is_file():
        print(f"\n{Colors.RED}❌ Log file not found: {log_file}{Colors.RESET}\n")
        return

    print(f"\n{Colors.BRIGHT_CYAN}📄 Reading: {log_file}{Colors.RESET}")
    print(f"{Colors.DIM}{'─' * 80}{Colors.RESET}")

    try:
        with open(log_file, "r", encoding="utf-8") as f:
            content = f.read()
        print(content)
        print(f"{Colors.DIM}{'─' * 80}{Colors.RESET}")
        print(f"\n{Colors.GREEN}✅ End of file{Colors.RESET}\n")
    except Exception as e:
        print(f"\n{Colors.RED}❌ Error reading file: {e}{Colors.RESET}\n")


def print_banner():
    """Print welcome banner with proper alignment"""
    BOX_WIDTH = 58
    banner_text = f"{Colors.BOLD}🤖 Box Agent - Multi-turn Interactive Session{Colors.RESET}"
    banner_width = calculate_display_width(banner_text)

    # Center the text with proper padding
    total_padding = BOX_WIDTH - banner_width
    left_padding = total_padding // 2
    right_padding = total_padding - left_padding

    print()
    print(f"{Colors.BOLD}{Colors.BRIGHT_CYAN}╔{'═' * BOX_WIDTH}╗{Colors.RESET}")
    print(
        f"{Colors.BOLD}{Colors.BRIGHT_CYAN}║{Colors.RESET}{' ' * left_padding}{banner_text}{' ' * right_padding}{Colors.BOLD}{Colors.BRIGHT_CYAN}║{Colors.RESET}"
    )
    print(f"{Colors.BOLD}{Colors.BRIGHT_CYAN}╚{'═' * BOX_WIDTH}╝{Colors.RESET}")
    print()


def print_help():
    """Print help information"""
    from box_agent.terminal_commands import command_entries, command_label
    commands = "\n".join(f"  {Colors.BRIGHT_GREEN}{command_label(entry.name):18}{Colors.RESET} {entry.description}"
                         for entry in command_entries())
    help_text = f"""
{Colors.BOLD}{Colors.BRIGHT_YELLOW}Available Commands:{Colors.RESET}
{commands}

{Colors.BOLD}{Colors.BRIGHT_YELLOW}Keyboard Shortcuts:{Colors.RESET}
  {Colors.BRIGHT_CYAN}Esc{Colors.RESET}        - Cancel current agent execution
  {Colors.BRIGHT_CYAN}Ctrl+C{Colors.RESET}     - Exit program
  {Colors.BRIGHT_CYAN}Ctrl+U{Colors.RESET}     - Clear current input line
  {Colors.BRIGHT_CYAN}Ctrl+L{Colors.RESET}     - Clear screen
  {Colors.BRIGHT_CYAN}Ctrl+J{Colors.RESET}     - Insert newline (also Ctrl+Enter)
  {Colors.BRIGHT_CYAN}Tab{Colors.RESET}        - Auto-complete commands
  {Colors.BRIGHT_CYAN}↑/↓{Colors.RESET}        - Browse command history

{Colors.BOLD}{Colors.BRIGHT_YELLOW}Usage:{Colors.RESET}
  - Enter your task directly, Agent will help you complete it
  - Agent remembers all conversation content in this session
  - Use {Colors.BRIGHT_GREEN}/clear(new){Colors.RESET} to start a new session (sandbox variables persist)
  - Use {Colors.BRIGHT_GREEN}/clear_all{Colors.RESET} to start completely fresh (kills sandbox kernel)
  - Press {Colors.BRIGHT_CYAN}Enter{Colors.RESET} to submit your message
  - Use {Colors.BRIGHT_CYAN}Ctrl+J{Colors.RESET} to insert line breaks within your message
"""
    print(help_text)


def print_session_info(agent: Agent, workspace_dir: Path, model: str):
    """Print session information with proper alignment"""
    BOX_WIDTH = 58

    def print_info_line(text: str):
        """Print a single info line with proper padding"""
        # Account for leading space
        text_width = calculate_display_width(text)
        padding = max(0, BOX_WIDTH - 1 - text_width)
        print(f"{Colors.DIM}│{Colors.RESET} {text}{' ' * padding}{Colors.DIM}│{Colors.RESET}")

    # Top border
    print(f"{Colors.DIM}┌{'─' * BOX_WIDTH}┐{Colors.RESET}")

    # Header (centered)
    header_text = f"{Colors.BRIGHT_CYAN}Session Info{Colors.RESET}"
    header_width = calculate_display_width(header_text)
    header_padding_total = BOX_WIDTH - 1 - header_width  # -1 for leading space
    header_padding_left = header_padding_total // 2
    header_padding_right = header_padding_total - header_padding_left
    print(f"{Colors.DIM}│{Colors.RESET} {' ' * header_padding_left}{header_text}{' ' * header_padding_right}{Colors.DIM}│{Colors.RESET}")

    # Divider
    print(f"{Colors.DIM}├{'─' * BOX_WIDTH}┤{Colors.RESET}")

    # Info lines
    print_info_line(f"Model: {model}")
    print_info_line(f"Workspace: {workspace_dir}")
    print_info_line(f"Message History: {len(agent.messages)} messages")
    print_info_line(f"Available Tools: {len(agent.tools)} tools")

    # Bottom border
    print(f"{Colors.DIM}└{'─' * BOX_WIDTH}┘{Colors.RESET}")
    print()
    print(f"{Colors.DIM}Type {Colors.BRIGHT_GREEN}/help{Colors.DIM} for help, {Colors.BRIGHT_GREEN}/exit{Colors.DIM} to quit{Colors.RESET}")
    print()


def print_stats(agent: Agent, session_start: datetime):
    """Print session statistics"""
    duration = datetime.now() - session_start
    hours, remainder = divmod(int(duration.total_seconds()), 3600)
    minutes, seconds = divmod(remainder, 60)

    # Count different types of messages
    user_msgs = sum(1 for m in agent.messages if m.role == "user")
    assistant_msgs = sum(1 for m in agent.messages if m.role == "assistant")
    tool_msgs = sum(1 for m in agent.messages if m.role == "tool")

    print(f"\n{Colors.BOLD}{Colors.BRIGHT_CYAN}Session Statistics:{Colors.RESET}")
    print(f"{Colors.DIM}{'─' * 40}{Colors.RESET}")
    print(f"  Session Duration: {hours:02d}:{minutes:02d}:{seconds:02d}")
    print(f"  Total Messages: {len(agent.messages)}")
    print(f"    - User Messages: {Colors.BRIGHT_GREEN}{user_msgs}{Colors.RESET}")
    print(f"    - Assistant Replies: {Colors.BRIGHT_BLUE}{assistant_msgs}{Colors.RESET}")
    print(f"    - Tool Calls: {Colors.BRIGHT_YELLOW}{tool_msgs}{Colors.RESET}")
    print(f"  Available Tools: {len(agent.tools)}")
    if agent.api_total_tokens > 0:
        print(f"  API Tokens Used: {Colors.BRIGHT_MAGENTA}{agent.api_total_tokens:,}{Colors.RESET}")
    print(f"{Colors.DIM}{'─' * 40}{Colors.RESET}\n")


def _session_stats(agent: Agent, session_start: datetime) -> dict[str, Any]:
    duration = datetime.now() - session_start
    return {
        "duration_seconds": int(duration.total_seconds()),
        "messages": {
            "total": len(agent.messages),
            "user": sum(1 for m in agent.messages if m.role == "user"),
            "assistant": sum(1 for m in agent.messages if m.role == "assistant"),
            "tool": sum(1 for m in agent.messages if m.role == "tool"),
        },
        "available_tools": len(agent.tools),
        "api_total_tokens": agent.api_total_tokens,
    }


def print_goal_status(agent: Agent) -> None:
    """Print the current session goal."""
    if agent.goal is None:
        print(f"\n{Colors.DIM}No active goal. Use /goal <objective> to set one.{Colors.RESET}\n")
        return

    status_color = {
        "active": Colors.BRIGHT_GREEN,
        "paused": Colors.YELLOW,
        "complete": Colors.BRIGHT_BLUE,
        "blocked": Colors.BRIGHT_YELLOW,
    }.get(agent.goal.status, Colors.BRIGHT_WHITE)
    print(f"\n{Colors.BOLD}{Colors.BRIGHT_CYAN}Current Goal:{Colors.RESET}")
    print(f"{Colors.DIM}{'─' * 40}{Colors.RESET}")
    print(f"  Status   : {status_color}{agent.goal.status}{Colors.RESET}")
    print(f"  Objective: {agent.goal.objective}")
    print(f"  Created  : {agent.goal.created_at}")
    print(f"  Updated  : {agent.goal.updated_at}")
    if agent.goal.completed_by:
        print(f"  Completed: {agent.goal.completed_by}")
    if agent.goal.blocked_reason:
        print(f"  Blocked  : {agent.goal.blocked_reason}")
    if agent.goal.progress:
        print("  Progress :")
        for item in agent.goal.progress:
            print(f"    - {item}")
    if agent.goal.evidence:
        print("  Evidence :")
        for item in agent.goal.evidence:
            print(f"    - {item}")
    print(f"{Colors.DIM}{'─' * 40}{Colors.RESET}\n")


def _goal_store_path(workspace_dir: Path) -> Path:
    key = hashlib.sha256(str(workspace_dir.expanduser().absolute()).encode("utf-8")).hexdigest()[:24]
    return state_path('goals') / f"{key}.json"


def _load_goal_state(workspace_dir: Path) -> GoalState | None:
    path = _goal_store_path(workspace_dir)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    goal_data = data.get("goal") if isinstance(data, dict) else data
    return goal_state_from_payload(goal_data)


def _save_goal_state(workspace_dir: Path, goal: GoalState | None) -> None:
    path = _goal_store_path(workspace_dir)
    if goal is None:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "workspace": str(workspace_dir.expanduser().absolute()),
        "goal": goal_payload(goal),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _restore_cli_goal(agent: Agent, workspace_dir: Path) -> GoalState | None:
    goal = _load_goal_state(workspace_dir)
    if goal is None:
        return None
    agent.goal = goal
    return goal


def handle_goal_command(agent: Agent, command_line: str) -> None:
    """Handle /goal lifecycle commands for the interactive CLI."""
    parts = command_line.split(maxsplit=1)
    arg = parts[1].strip() if len(parts) > 1 else ""

    if not arg or arg.lower() == "status":
        print_goal_status(agent)
        return

    action_parts = arg.split(maxsplit=1)
    subcommand = action_parts[0].lower()
    remainder = action_parts[1].strip() if len(action_parts) > 1 else ""

    if subcommand == "set":
        if not remainder:
            print(f"{Colors.RED}❌ Goal objective is required.{Colors.RESET}\n")
            return
        try:
            goal = agent.set_goal(remainder)
        except ValueError as exc:
            print(f"{Colors.RED}❌ {exc}{Colors.RESET}\n")
            return
        print(f"{Colors.GREEN}✅ Goal set:{Colors.RESET} {goal.objective}")
        print(f"{Colors.DIM}   Future turns will include this objective until paused, completed, blocked, or cleared.{Colors.RESET}\n")
        return

    if subcommand == "pause":
        if agent.pause_goal() is None:
            print(f"{Colors.YELLOW}⚠️  No goal to pause.{Colors.RESET}\n")
        else:
            print(f"{Colors.GREEN}✅ Goal paused. Use /goal resume to continue it.{Colors.RESET}\n")
        return

    if subcommand == "resume":
        if agent.resume_goal() is None:
            print(f"{Colors.YELLOW}⚠️  No goal to resume.{Colors.RESET}\n")
        else:
            print(f"{Colors.GREEN}✅ Goal resumed.{Colors.RESET}\n")
        return

    if subcommand == "progress":
        if not remainder:
            print(f"{Colors.RED}❌ Progress text is required.{Colors.RESET}\n")
            return
        if agent.update_goal_progress([remainder]) is None:
            print(f"{Colors.YELLOW}⚠️  No goal to update.{Colors.RESET}\n")
        else:
            print(f"{Colors.GREEN}✅ Goal progress recorded.{Colors.RESET}\n")
        return

    if subcommand == "block":
        if not remainder:
            print(f"{Colors.RED}❌ Blocked reason is required.{Colors.RESET}\n")
            return
        try:
            blocked = agent.block_goal(remainder)
        except ValueError as exc:
            print(f"{Colors.RED}❌ {exc}{Colors.RESET}\n")
            return
        if blocked is None:
            print(f"{Colors.YELLOW}⚠️  No goal to block.{Colors.RESET}\n")
        else:
            print(f"{Colors.YELLOW}⚠️  Goal blocked:{Colors.RESET} {remainder}\n")
        return

    if subcommand == "clear":
        if agent.clear_goal() is None:
            print(f"{Colors.YELLOW}⚠️  No goal to clear.{Colors.RESET}\n")
        else:
            print(f"{Colors.GREEN}✅ Goal cleared.{Colors.RESET}\n")
        return

    if subcommand == "complete":
        evidence = [remainder] if remainder else ["Completed via CLI /goal complete."]
        if agent.complete_goal(evidence=evidence, completed_by="cli") is None:
            print(f"{Colors.YELLOW}⚠️  No goal to complete.{Colors.RESET}\n")
        else:
            print(f"{Colors.GREEN}✅ Goal marked complete. Use /goal clear to remove it.{Colors.RESET}\n")
        return

    try:
        goal = agent.set_goal(arg)
    except ValueError as exc:
        print(f"{Colors.RED}❌ {exc}{Colors.RESET}\n")
        return
    print(f"{Colors.GREEN}✅ Goal set:{Colors.RESET} {goal.objective}")
    print(f"{Colors.DIM}   Future turns will include this objective until paused, completed, or cleared.{Colors.RESET}\n")


def cmd_goal(
    workspace_dir: Path,
    action: str = "status",
    text: list[str] | None = None,
    evidence: list[str] | None = None,
    progress: list[str] | None = None,
    json_output: bool = False,
    session_id: str | None = None,
) -> int:
    """Scriptable CLI goal management with one action policy for both stores."""
    from box_agent.session_control import SessionService
    logical_session_id = (session_id or "").strip()
    opened = (SessionService(default_session_root()).open_or_create(
        logical_session_id,
        cwd=workspace_dir, origin="cli",
    ) if logical_session_id else None)
    log = opened.log if opened is not None else None
    try:
        def save_goal(value):
            if log is not None:
                log.append("goal/change", {"goal": goal_payload(value)})
                log.flush()
            else:
                _save_goal_state(workspace_dir, value)

        action = (action or "status").strip().lower()
        text_value = " ".join(text or []).strip()
        evidence_items = [item.strip() for item in (evidence or []) if item.strip()]
        progress_items = [item.strip() for item in (progress or []) if item.strip()]
        goal = goal_state_from_payload(log.replay().goal) if log is not None else _load_goal_state(workspace_dir)
        now = datetime.now().isoformat()

        def emit(ok: bool = True, error: str | None = None) -> int:
            if json_output:
                payload = {"ok": ok, "goal": goal_payload(goal)}
                if opened is not None:
                    payload.update(sessionId=logical_session_id, resumed=opened.resumed)
                if error:
                    payload["error"] = error
                _json_print(payload)
            else:
                if error:
                    print(f"{Colors.RED}❌ {error}{Colors.RESET}")
                elif goal is None:
                    print(f"{Colors.DIM}No goal for workspace: {workspace_dir}{Colors.RESET}")
                else:
                    temp_agent = Agent.__new__(Agent)
                    temp_agent.goal = goal
                    print_goal_status(temp_agent)
            return 0 if ok else 1

        if action in ("status", "get"):
            return emit()

        if action == "set":
            if not text_value:
                return emit(False, "Goal objective is required.")
            goal = GoalState(
                objective=text_value,
                status="active",
                created_at=now,
                updated_at=now,
                evidence=evidence_items,
                progress=progress_items,
            )
            save_goal(goal)
            return emit()

        if action == "clear":
            goal = None
            save_goal(None)
            return emit()

        if goal is None:
            return emit(False, "No goal is set for this workspace.")

        if action == "pause":
            goal.status = "paused"
            goal.updated_at = now
        elif action == "resume":
            goal.status = "active"
            goal.blocked_reason = None
            goal.updated_at = now
        elif action == "complete":
            goal.status = "complete"
            goal.blocked_reason = None
            if text_value:
                evidence_items.append(text_value)
            if not evidence_items:
                evidence_items.append("Completed via `box-agent goal complete`.")
            for item in evidence_items:
                if item not in goal.evidence:
                    goal.evidence.append(item)
            for item in progress_items:
                if item not in goal.progress:
                    goal.progress.append(item)
            goal.completed_by = "cli"
            goal.updated_at = now
        elif action == "progress":
            if text_value:
                progress_items.append(text_value)
            if not progress_items:
                return emit(False, "Progress text is required.")
            for item in progress_items:
                if item not in goal.progress:
                    goal.progress.append(item)
            for item in evidence_items:
                if item not in goal.evidence:
                    goal.evidence.append(item)
            goal.updated_at = now
        elif action == "block":
            reason = text_value
            if not reason:
                return emit(False, "Blocked reason is required.")
            goal.status = "blocked"
            goal.blocked_reason = reason
            for item in evidence_items:
                if item not in goal.evidence:
                    goal.evidence.append(item)
            for item in progress_items:
                if item not in goal.progress:
                    goal.progress.append(item)
            goal.updated_at = now
        else:
            return emit(False, f"Unknown goal action: {action}")

        save_goal(goal)
        return emit()
    finally:
        if log is not None:
            log.close()


def _workspace_from_args(args: argparse.Namespace) -> Path:
    if getattr(args, "workspace", None):
        return Path(args.workspace).expanduser().absolute()
    return Path.cwd()


def parse_args() -> argparse.Namespace:
    """Parse command line arguments

    Returns:
        Parsed arguments
    """
    from box_agent.cli_settings import PERMISSION_MODES

    parser = argparse.ArgumentParser(
        description="Box Agent - AI assistant with file tools and MCP support",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  box-agent                              # Use current directory as workspace
  box-agent --workspace /path/to/dir     # Use specific workspace directory
  box-agent --task "create a report" --json
  box-agent --goal "Ship CLI parity" --task "finish the tests"
  box-agent goal status
  box-agent goal complete --evidence "uv run pytest tests/ -q passed"
  box-agent --task "create a PPT" --force-plan-start
  box-agent setup                        # Run first-time setup wizard
  box-agent config                       # Show current configuration
  box-agent config --get model           # Print one config value
  box-agent config --set max_steps 300   # Update one config value
  box-agent config --edit                # Open config file in editor
  box-agent doctor                       # Check environment and connectivity
  box-agent doctor --json                # Machine-readable health check
  box-agent log                          # Show log directory and recent files
  box-agent log agent_run_xxx.log        # Read a specific log file
  box-agent trace-viewer                 # Open the offline session trace viewer
        """,
    )
    parser.add_argument(
        "--workspace",
        "-w",
        type=str,
        default=None,
        help="Workspace directory (default: current directory)",
    )
    parser.add_argument(
        "--workspace-type",
        choices=("general", "code"),
        default=None,
        help="Persist the workspace type in ~/.box-agent/config/workspaces.json",
    )
    parser.add_argument(
        "--task",
        "-t",
        type=str,
        default=None,
        help="Execute a task non-interactively and exit",
    )
    parser.add_argument(
        "--goal",
        type=str,
        default=None,
        help="Set or replace the persistent workspace goal before starting interactive/--task mode",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON where supported (doctor/config; --task appends a summary)",
    )
    parser.add_argument(
        "--no-verify-api",
        action="store_true",
        help="Skip the startup API connectivity probe before running the agent",
    )
    parser.add_argument(
        "--deep-think",
        action="store_true",
        help="Enable model thinking mode for providers that support it",
    )
    parser.add_argument(
        "--force-plan-start",
        action="store_true",
        help="Force the next agent turn to publish a structured plan first",
    )
    parser.add_argument(
        "--no-goal-autopilot",
        action="store_true",
        help="Disable automatic continuation for active durable goals in --task mode",
    )
    parser.add_argument(
        "--version",
        "-v",
        action="version",
        version=f"box-agent {__version__}",
    )
    parser.add_argument(
        "--no-sandbox",
        action="store_true",
        help="Disable Jupyter sandbox mode (sandbox is enabled by default)",
    )

    parser.add_argument(
        "--session-id", dest="session_id", default=None,
        nargs="?", const="latest",
        help="Resume or create a durable logical Session by ID",
    )
    parser.add_argument("--resume", dest="resume_session_id", nargs="?", const="latest", default=None,
                        help="Resume an existing session by ID or unique prefix; omit ID for the latest workspace session")
    parser.add_argument("--print", "-p", dest="print_prompt", nargs="?", const="", default=None,
                        help="Print a response and exit; ignore terminal stdin. Piped input precedes TEXT; with TEXT, wait up to 3 seconds for data, then read to EOF. Without TEXT, read stdin to EOF")
    parser.add_argument("--output-format", choices=("text", "json", "stream-json"), default="text")
    parser.add_argument("--input-format", choices=("text", "stream-json"), default="text")
    parser.add_argument("--continue", "-c", dest="continue_session", action="store_true",
                        help="Continue the latest session in this workspace")
    parser.add_argument("--fork-session", action="store_true", help="Fork the resumed session")
    parser.add_argument("--max-turns", metavar="N", help="Limit the step budget for this run")
    parser.add_argument("--append-system-prompt", metavar="TEXT", help="Append working instructions")
    parser.add_argument("--agent", help="Select the main-session agent profile")
    parser.add_argument("--default-agent", help="Save the default agent profile before starting")
    parser.add_argument("--model", help="Model ID or Office Raccoon catalog display name")
    parser.add_argument("--model-profile", dest="model_profile_revision", help="Select a saved provider profile revision")
    parser.add_argument("--effort", help="Provider-supported effort (Office Raccoon: low, medium, high, xhigh, max)")
    parser.add_argument("--permission-mode", choices=PERMISSION_MODES)
    parser.add_argument("--mcp-config", action="append", default=[], metavar="PATH_OR_JSON",
                        help="Add MCP servers from a JSON file or string (repeatable)")
    parser.add_argument("--allowedTools", action="append", default=[], metavar="RULES",
                        help="Approve matching tool calls without confirmation")
    parser.add_argument("--disallowedTools", action="append", default=[], metavar="RULES",
                        help="Deny matching tool calls")
    parser.add_argument("--add-dir", action="append", default=[], metavar="PATH",
                        help="Allow access to an additional directory (repeatable)")
    parser.add_argument("--approve-plan", action="store_true", help="Approve the saved pending plan when resuming a session")
    parser.add_argument("--auto-compact", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--compact-threshold", type=float)
    parser.add_argument("--token-budget", type=int)
    parser.add_argument("--execution-profile", choices=("fast", "standard", "deep"))
    parser.add_argument("--theme", choices=("auto", "dark", "light", "plain"))
    parser.add_argument("--verbose", action="store_true", default=None)
    parser.add_argument("--attach", action="append", default=[], metavar="PATH",
                        help="Attach a workspace file/image (repeatable)")
    parser.add_argument("--config-file", "--config", dest="config_file", metavar="PATH",
                        help="Use an explicit provider configuration file")

    # Subcommands
    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    for name, help_text in (
        ("agents", "Manage main-session agent profiles"),
        ("settings", "Manage terminal defaults without connecting to an API"),
        ("mcp", "Manage scoped MCP configuration without starting a server"),
        ("sessions", "Manage durable sessions and their recycle directory"),
        ("plugins", "Install and manage native Python plugin packages"),
        ("skills", "Install and manage local or project skills"),
        ("login", "Use Office login or enter access tokens privately"),
        ("logout", "Remove terminal login credentials"),
        ("auth", "Show or refresh login status"),
        ("init", "Create project guidance without replacing existing instructions"),
    ):
        local = subparsers.add_parser(name, help=help_text)
        local.add_argument("arguments", nargs=argparse.REMAINDER)
        if name == "login":
            local.add_argument("--office-auth", metavar="PATH")
            local.add_argument("--token", action="store_true")

    # log subcommand
    log_parser = subparsers.add_parser("log", help="Show log directory or read log files")
    log_parser.add_argument(
        "filename",
        nargs="?",
        default=None,
        help="Log filename to read (optional, shows directory if omitted)",
    )

    # goal subcommand
    goal_parser = subparsers.add_parser("goal", help="Show or manage the persistent workspace goal")
    goal_parser.add_argument(
        "action",
        nargs="?",
        default="status",
        help="Goal action: status, set, pause, resume, complete, clear, progress, block",
    )
    goal_parser.add_argument(
        "text",
        nargs="*",
        default=[],
        help="Objective, evidence, progress text, or blocked reason depending on the action",
    )
    goal_parser.add_argument(
        "--evidence",
        action="append",
        default=[],
        help="Evidence entry to append (repeatable)",
    )
    goal_parser.add_argument(
        "--progress",
        action="append",
        default=[],
        help="Progress entry to append (repeatable)",
    )
    goal_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable goal status",
    )
    goal_parser.add_argument(
        "--workspace",
        "-w",
        type=str,
        default=None,
        help="Workspace directory for this goal command",
    )

    goal_parser.add_argument(
        "--session-id", "--resume", dest="session_id", default=argparse.SUPPRESS,
        help="Read or update the canonical SessionLog by ID",
    )

    # setup subcommand
    subparsers.add_parser("setup", help="Run first-time setup wizard")

    # config subcommand
    config_parser = subparsers.add_parser("config", help="Show or edit configuration")
    config_parser.add_argument(
        "--edit",
        "-e",
        action="store_true",
        help="Open config file in editor",
    )
    config_parser.add_argument(
        "key",
        nargs="?",
        default=None,
        help="Config key to print, for example model or tools.enable_mcp",
    )
    config_parser.add_argument(
        "--get",
        dest="get_key",
        default=None,
        help="Print a single config value",
    )
    config_parser.add_argument(
        "--set",
        dest="set_pair",
        nargs=2,
        metavar=("KEY", "VALUE"),
        default=None,
        help="Update one config value; VALUE is parsed as YAML",
    )
    config_parser.add_argument(
        "--list",
        action="store_true",
        help="Show the expanded config summary",
    )
    config_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON",
    )
    config_parser.add_argument(
        "--show-secrets",
        action="store_true",
        help="Show raw secret values instead of masked values",
    )

    # doctor subcommand
    doctor_parser = subparsers.add_parser("doctor", help="Check environment and connectivity")
    doctor_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON",
    )

    # install-browser subcommand
    subparsers.add_parser(
        "install-browser",
        help="Install the Playwright SDK and Chromium for browser tools and PPT export (~200MB)",
    )

    subparsers.add_parser(
        "trace-viewer",
        help="Open the offline developer viewer for session trace JSONL files",
    )

    subparsers.add_parser("install-cua", help="Install the CuaDriver runtime for desktop control")

    # install-node subcommand
    node_parser = subparsers.add_parser(
        "install-node",
        help="Install Box-Agent managed Node.js runtime for skills (Windows, Linux)",
    )
    node_parser.add_argument(
        "--version",
        default=DEFAULT_NODE_VERSION,
        help=f"Node.js version to install (default: {DEFAULT_NODE_VERSION})",
    )

    return parser.parse_args()


def _resolve_terminal_config_path(config_file: str | Path | None = None, *, create: bool = False) -> Path:
    from box_agent.terminal_auth import default_raccoon_config, terminal_config_path

    if config_file is not None:
        path = Path(config_file).expanduser()
    else:
        default = Config.find_config_file("config.yaml")
        if default is None:
            default = Config._ensure_user_config() if create else state_path("config/config.yaml")
        path = terminal_config_path(default)
    if create and not path.exists():
        default_raccoon_config(path)
    return path


def cmd_setup(config_file: str | Path | None = None):
    """Run the first-time setup wizard."""
    config_path = _resolve_terminal_config_path(config_file, create=True)
    print(f"{Colors.DIM}Config file: {config_path}{Colors.RESET}\n")
    run_setup_wizard(config_path)


def cmd_config(
    edit: bool = False,
    get_key: str | None = None,
    set_pair: tuple[str, str] | None = None,
    list_all: bool = False,
    json_output: bool = False,
    show_secrets: bool = False,
    config_file: str | Path | None = None,
) -> int:
    """Show, read, edit, or update configuration."""
    config_path = _resolve_terminal_config_path(config_file, create=set_pair is not None)
    if not config_path.exists():
        return _config_exit_error("No config.yaml found. Run `box-agent setup` first.", json_output)

    if edit:
        import os

        editor = os.environ.get("EDITOR")
        if not editor:
            editor = "vi"
        if not json_output:
            print(f"{Colors.BOLD}Config file:{Colors.RESET} {config_path}")
            print(f"{Colors.DIM}Opening with {editor}...{Colors.RESET}")
        result = subprocess.run([editor, str(config_path)], check=False)
        return result.returncode

    if set_pair is not None:
        key, raw_value = set_pair
        old_text: str | None = None
        try:
            data = _load_config_yaml(config_path)
            yaml_parts = _normalize_config_path(key)
            value = _parse_config_value(raw_value)
            old_text = config_path.read_text(encoding="utf-8")
            _set_nested(data, yaml_parts, value)
            config_path.write_text(dump_terminal_config(data), encoding="utf-8")
            Config.from_yaml(config_path)
        except Exception as e:
            if old_text is not None:
                config_path.write_text(old_text, encoding="utf-8")
            return _config_exit_error(f"Failed to update config: {_config_error_details(e)}", json_output)

        display_value = value if show_secrets else _config_display_value(value, yaml_parts)
        if json_output:
            _json_print({
                "ok": True,
                "config_file": str(config_path),
                "key": key,
                "value": display_value,
            })
        else:
            print(f"{Colors.GREEN}✅ Updated {key} = {display_value!r}{Colors.RESET}")
            print(f"{Colors.DIM}Config file: {config_path}{Colors.RESET}")
        return 0

    try:
        config = Config.from_yaml(config_path)
    except Exception as e:
        return _config_exit_error(f"Could not parse config: {_config_error_details(e)}", json_output)

    summary = _config_summary(config, config_path, show_secrets=show_secrets)
    if get_key:
        try:
            display_parts = _normalize_display_path(get_key)
            value = _get_nested(summary, display_parts)
        except (KeyError, ValueError):
            return _config_exit_error(f"Unknown config key: {get_key}", json_output)
        if _is_secret_path(display_parts) and not show_secrets:
            value = _mask_secret(value)
        if json_output:
            _json_print({"ok": True, "key": get_key, "value": value})
        else:
            print(value)
        return 0

    if json_output:
        _json_print({"ok": True, **summary})
    else:
        _print_config_summary(summary)
        if not list_all:
            print(f"\n{Colors.DIM}Use `box-agent config --list --json` for a machine-readable view.{Colors.RESET}")
            print(f"{Colors.DIM}Use `box-agent config --set KEY VALUE` to update a setting.{Colors.RESET}")
    return 0


def build_cli_env_context():
    """Build host-style environment facts for standalone CLI sessions."""
    from box_agent.env_context import EnvContext
    from box_agent.tools.obsidian_tool import load_obsidian_config

    obsidian_config = load_obsidian_config()
    if not obsidian_config:
        return None
    return EnvContext.from_meta(
        {
            "platform": platform.system().lower(),
            "obsidian": obsidian_config,
        }
    )


def _resolve_obsidian_cli(cli_path: str | None) -> str | None:
    candidate = (cli_path or "").strip() or "obsidian"
    if "/" in candidate or "\\" in candidate:
        candidate = str(Path(candidate).expanduser())
    return shutil.which(candidate)


def _doctor_check(status: str, message: str, **details: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"status": status, "message": message}
    payload.update(details)
    return payload


def _doctor_status_prefix(status: str) -> str:
    return {
        "ok": "✅",
        "warning": "⚠️ ",
        "error": "❌",
        "skipped": "⏭️ ",
    }.get(status, "ℹ️ ")


def _doctor_line(name: str, result: dict[str, Any]) -> str:
    return f"  {_doctor_status_prefix(str(result.get('status')))} {name:<9} — {result.get('message', '')}"


def _doctor_obsidian_status() -> dict[str, Any]:
    from box_agent.tools.obsidian_tool import load_obsidian_config, obsidian_config_path

    config_path = obsidian_config_path()
    config = load_obsidian_config()
    if not config and not config_path.exists():
        return _doctor_check(
            "warning",
            "not configured (officev3 will create obsidian.json after Vault binding)",
            config_file=str(config_path),
        )
    if config.get("enabled") is False:
        return _doctor_check(
            "warning",
            "disabled (bind a Vault in officev3 Settings → Connect Data Sources)",
            config_file=str(config_path),
        )

    problems: list[str] = []
    vault_path = config.get("vault_path")
    vault: Path | None = None
    if isinstance(vault_path, str) and vault_path.strip():
        vault = Path(vault_path).expanduser()
        if not vault.exists() or not vault.is_dir():
            problems.append(f"Vault missing or not a directory: {vault}")
        elif not (vault / ".obsidian").is_dir():
            problems.append(f"Vault missing .obsidian: {vault}")
    else:
        problems.append("Vault not configured")

    cli_path = config.get("cli_path") if isinstance(config.get("cli_path"), str) else None
    resolved_cli = _resolve_obsidian_cli(cli_path)
    if not resolved_cli:
        problems.append(f"CLI not found: {(cli_path or 'obsidian').strip() or 'obsidian'}")

    if problems:
        return _doctor_check(
            "error",
            "; ".join(problems),
            config_file=str(config_path),
            vault_path=vault_path,
            cli_path=cli_path,
        )

    vault_label = config.get("vault_name") if isinstance(config.get("vault_name"), str) else None
    if not vault_label and vault is not None:
        vault_label = vault.name
    return _doctor_check(
        "ok",
        f"Vault: {vault_label or 'configured'}; CLI: {resolved_cli}",
        config_file=str(config_path),
        vault_path=str(vault) if vault else "",
        cli_path=resolved_cli,
    )


def _doctor_obsidian_status_line() -> str:
    return _doctor_line("Obsidian", _doctor_obsidian_status())


def _doctor_check_obsidian() -> None:
    print(_doctor_obsidian_status_line())


def _doctor_prompt_status(config: Config | None = None) -> dict[str, Any]:
    """Report prompt template overrides that drifted from this version."""
    from box_agent.config import PROMPT_TEMPLATE_FILES, prompt_override_drift

    drifted = []
    for filename in PROMPT_TEMPLATE_FILES:
        attr = {"system_prompt.md": "system_prompt_path", "analysis_prompt.md": "analysis_prompt_path",
                "code_prompt.md": "code_prompt_path"}[filename]
        configured = getattr(config.agent, attr) if config is not None else filename
        path = Config._find_config_file(configured)
        drift = prompt_override_drift(path, filename) if path is not None else None
        if drift is not None:
            drifted.append({"file": filename, **drift})
    if not drifted:
        return _doctor_check("ok", "packaged prompt templates in use (or overrides up to date)")
    names = ", ".join(f"{item['path']} ({item['error']})" if item.get("error") else
                      f"{item['path']} (missing {len(item['missing'])}, unknown {len(item['unknown'])})"
                      for item in drifted)
    return _doctor_check("warning", f"outdated prompt override: {names}", overrides=drifted)


def _doctor_config_status(config_file: str | Path | None = None) -> tuple[dict[str, Any], Config | None]:
    config_path = _resolve_terminal_config_path(config_file)
    config = None
    if not config_path.exists():
        return _doctor_check("error", "config.yaml not found (run `box-agent setup`)"), None
    try:
        config = Config.from_yaml(config_path)
        return _doctor_check("ok", str(config_path), config_file=str(config_path)), config
    except Exception as e:
        return _doctor_check("error", f"parse error: {e}", config_file=str(config_path)), None


async def _probe_llm_api(client: LLMClient):
    """Run one tool-free connectivity probe classified as an internal helper call."""
    probe_llm, _ = resolve_model_client(
        client,
        task="验证模型服务连通性",
        strategy="utility",
        task_tags=("general", "fast"),
        required_ability_level=1,
        max_output_tokens_cap=_CLI_PROBE_MAX_OUTPUT_TOKENS,
    )
    return await probe_llm.generate(
        messages=[Message(role="user", content="hi")],
        thinking_enabled=False,
        call_kind="utility",
    )


async def _doctor_api_status(config: Config | None) -> dict[str, Any]:
    if config is None:
        return _doctor_check("skipped", "skipped (no valid config)")
    try:
        from box_agent.retry import RetryConfig as DoctorRetryConfig
        from box_agent.schema import LLMProvider as LP

        provider = LP.ANTHROPIC if config.llm.provider.lower() == "anthropic" else LP.OPENAI
        no_retry = DoctorRetryConfig(enabled=False, max_retries=0)
        client = build_llm_client(
            client_factory=LLMClient,
            api_key=config.llm.api_key,
            provider=provider,
            api_base=config.llm.api_base,
            model=config.llm.model,
            retry_config=no_retry,
            max_output_tokens=config.llm.max_output_tokens,
            max_request_body_bytes=config.llm.max_request_body_bytes,
            auth_file=config.llm.auth_file,
            timeout=config.llm.timeout,
            reasoning_effort_when_disabled=config.llm.reasoning_effort_when_disabled,
            image_input=config.llm.image_input,
        )
        response = await _probe_llm_api(client)
        if response and response.content:
            return _doctor_check(
                "ok",
                f"{config.llm.api_base} ({config.llm.model})",
                api_base=config.llm.api_base,
                provider=config.llm.provider,
                model=config.llm.model,
            )
        return _doctor_check("error", f"empty response from {config.llm.api_base}")
    except Exception as e:
        return _doctor_check("error", str(e))


def _doctor_sandbox_status() -> dict[str, Any]:
    try:
        import jupyter_client  # noqa: F401

        kernel_dir = Path.home() / "Library" / "Jupyter" / "kernels" / "mini-agent-sandbox"
        if not kernel_dir.exists():
            # Try the generic jupyter data path
            try:
                specs = jupyter_client.kernelspec.find_kernel_specs()
                kernel_dir = specs.get("mini-agent-sandbox")
            except Exception:
                kernel_dir = None
        if kernel_dir:
            return _doctor_check("ok", "jupyter_client OK, kernel spec found", kernel_dir=str(kernel_dir))
        return _doctor_check("warning", "jupyter_client OK, but kernel spec 'mini-agent-sandbox' not found")
    except ImportError:
        return _doctor_check("error", "jupyter_client not installed")


def _doctor_mcp_status() -> dict[str, Any]:
    _user_mcp = state_path('config/mcp.json')
    mcp_path = _user_mcp if _user_mcp.exists() else Config.find_config_file("mcp.json")
    if mcp_path:
        return _doctor_check("ok", str(mcp_path), config_file=str(mcp_path))
    return _doctor_check("warning", "mcp.json not found (optional)")


async def cmd_doctor(json_output: bool = False, *, config_file: str | Path | None = None) -> int:
    """Check environment health: config, API, sandbox, MCP."""
    checks: dict[str, dict[str, Any]] = {}
    if not json_output:
        print(f"{Colors.BOLD}Box Agent Doctor{Colors.RESET}\n")

    checks["config"], config = _doctor_config_status(config_file) if config_file is not None else _doctor_config_status()
    if not json_output:
        print(_doctor_line("Config", checks["config"]))

    checks["prompts"] = _doctor_prompt_status(config)
    if not json_output:
        print(_doctor_line("Prompts", checks["prompts"]))

    checks["api"] = await _doctor_api_status(config)
    if not json_output:
        print(_doctor_line("API", checks["api"]))

    checks["sandbox"] = _doctor_sandbox_status()
    if not json_output:
        print(_doctor_line("Sandbox", checks["sandbox"]))

    checks["mcp"] = _doctor_mcp_status()
    if not json_output:
        print(_doctor_line("MCP", checks["mcp"]))

    checks["browser"] = _doctor_browser_status()
    if not json_output:
        print(_doctor_line("Browser", checks["browser"]))

    # Obsidian diagnostics are read-only; never start Obsidian or run write/open commands.
    checks["obsidian"] = _doctor_obsidian_status()
    if not json_output:
        print(_doctor_line("Obsidian", checks["obsidian"]))

    ok = not any(check.get("status") == "error" for check in checks.values())
    if json_output:
        _json_print({"ok": ok, "checks": checks})
    else:
        print()
    return 0 if ok else 1


def _default_browsers_path() -> Path:
    """Default Chromium cache directory shared by CLI install and ACP runtime."""
    return box_agent_home() / "browsers"


def _playwright_env() -> dict[str, str]:
    """Environment dict with PLAYWRIGHT_BROWSERS_PATH pinned to our default,
    unless the caller already set it explicitly."""
    import os
    env = os.environ.copy()
    env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(_default_browsers_path()))
    return env


def _cli_node_execution_env() -> tuple[str | None, dict[str, str]]:
    """Return the managed npx path and shared Skill execution environment."""
    runtime_context = build_skill_runtime_context(sandbox_mode=False)
    env = _playwright_env()
    managed_env = build_skill_execution_env(runtime_context, base_env=env)
    env.pop("npm_config_prefix", None)
    env.pop("npm_config_cache", None)
    env.update(managed_env)
    npx = runtime_context.get("node").env_vars.get("BOX_AGENT_NPX")
    return npx or shutil.which("npx", path=env.get("PATH")), env


def _doctor_browser_status() -> dict[str, Any]:
    """Check whether Node.js (npx) and Playwright Chromium are available."""
    npx, execution_env = _cli_node_execution_env()
    browsers_path = execution_env["PLAYWRIGHT_BROWSERS_PATH"]
    if not npx:
        return _doctor_check(
            "warning",
            "Node.js/npx not found (optional; needed for Playwright MCP)",
            browsers_path=browsers_path,
        )

    try:
        # 健康检查要快速返回：自动化调用常以 25 秒为上限，npx 冷启动
        # 或离线缓存异常时不能拖住整份 doctor 报告。
        dry_run = subprocess.run(
            [npx, "-y", "playwright", "install", "--dry-run", "chromium"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            env=execution_env,
        )
    except subprocess.TimeoutExpired:
        return _doctor_check(
            "warning",
            "unknown (timed out)",
            npx=npx,
            browsers_path=browsers_path,
        )

    combined = (dry_run.stdout or "") + (dry_run.stderr or "")
    # Playwright prints "browser: chromium ... <install location>" and omits
    # the "Install location" section when already installed. Use "Download url"
    # presence as the "needs download" signal.
    sdk = execution_env.get("BOX_AGENT_PLAYWRIGHT_MODULE_PATH")
    if dry_run.returncode == 0 and "Download url" not in combined:
        if not sdk:
            return _doctor_check(
                "warning",
                f"Chromium installed ({browsers_path}), but the Playwright SDK for Skills "
                "is missing; PPT export from HTML is unavailable (run `box-agent install-browser`)",
                npx=npx,
                browsers_path=browsers_path,
            )
        return _doctor_check(
            "ok",
            f"Chromium installed ({browsers_path})",
            npx=npx,
            browsers_path=browsers_path,
            playwright_sdk=sdk,
        )
    return _doctor_check(
        "warning",
        f"Chromium not installed in {browsers_path} (run `box-agent install-browser`)",
        npx=npx,
        browsers_path=browsers_path,
        returncode=dry_run.returncode,
    )


def _doctor_check_browser() -> None:
    print(_doctor_line("Browser", _doctor_browser_status()))


def _managed_playwright_install_command(
    execution_env: dict[str, str],
) -> tuple[list[str], str] | None:
    """Install the Skill Playwright SDK, then return its Chromium installer.

    Returns ``None`` (after printing why) when no managed npm/node is usable or
    the SDK install fails; the caller then falls back to ``npx playwright``.
    """
    root = execution_env.get("BOX_AGENT_SKILL_TOOLS_ROOT")
    search_path = execution_env.get("PATH")
    npm = execution_env.get("BOX_AGENT_NPM") or shutil.which("npm", path=search_path)
    node = execution_env.get("BOX_AGENT_NODE") or shutil.which("node", path=search_path)
    if not (root and npm and node):
        return None
    print(f"{Colors.DIM}Installing Playwright SDK into {root}{Colors.RESET}")
    try:
        installed = subprocess.run(
            [npm, "install", "-g", "--no-audit", "--no-fund", "playwright"],
            check=False,
            env=execution_env,
        )
    except OSError as exc:
        print(f"{Colors.YELLOW}⚠️  npm could not start: {exc}{Colors.RESET}")
        return None
    entry = managed_playwright_module(managed_node_modules_dir(Path(root)))
    if installed.returncode != 0 or entry is None:
        print(f"{Colors.YELLOW}⚠️  Playwright SDK install failed (exit {installed.returncode}).{Colors.RESET}")
        return None
    cli_js = entry.parent / "cli.js"
    return [node, str(cli_js), "install", "chromium"], "playwright install chromium"


async def cmd_install_browser() -> None:
    """Install the Skill Playwright SDK and Chromium, then enable Playwright MCP in mcp.json."""
    print(f"{Colors.BOLD}Box Agent · Install Browser Runtime{Colors.RESET}\n")

    npx, execution_env = _cli_node_execution_env()
    if not npx:
        print(f"{Colors.RED}❌ `npx` not found.{Colors.RESET}")
        print(f"{Colors.DIM}Install Node.js ≥ 18 first: https://nodejs.org/{Colors.RESET}")
        sys.exit(1)

    browsers_path = execution_env["PLAYWRIGHT_BROWSERS_PATH"]
    if browsers_path != "0":
        Path(browsers_path).mkdir(parents=True, exist_ok=True)

    print(f"{Colors.DIM}Target: {browsers_path}{Colors.RESET}")
    # Skills that export HTML to PPTX load the Playwright Node SDK. Install it
    # in the managed Skill tools prefix (picked up by every later session, CLI
    # and ACP alike) and let that same SDK download its matching Chromium.
    install_cmd = _managed_playwright_install_command(execution_env)
    try:
        if install_cmd is not None:
            install_cmd, label = install_cmd
            print(f"{Colors.DIM}Running: {label} (~200MB){Colors.RESET}\n")
            result = subprocess.run(install_cmd, check=False, env=execution_env)
        else:
            print(f"{Colors.YELLOW}⚠️  Could not install the Playwright SDK for Skills; "
                  f"PPT export from HTML will stay unavailable.{Colors.RESET}")
            print(f"{Colors.DIM}Running: npx -y playwright install chromium (~200MB){Colors.RESET}\n")
            result = subprocess.run(
                [npx, "-y", "playwright", "install", "chromium"],
                check=False,
                env=execution_env,
            )
    except KeyboardInterrupt:
        print(f"\n{Colors.YELLOW}⚠️  Interrupted.{Colors.RESET}")
        sys.exit(130)

    if result.returncode != 0:
        print(f"\n{Colors.RED}❌ Chromium install failed (exit {result.returncode}).{Colors.RESET}")
        sys.exit(result.returncode)

    print(f"\n{Colors.GREEN}✅ Chromium installed.{Colors.RESET}")

    # Enable the playwright server in the user's mcp.json
    mcp_path = _ensure_user_mcp_config()
    try:
        _enable_playwright_in_mcp(mcp_path)
        print(f"{Colors.GREEN}✅ Enabled `playwright` MCP server in:{Colors.RESET} {mcp_path}")
    except Exception as e:
        print(f"{Colors.YELLOW}⚠️  Could not auto-enable playwright in mcp.json: {e}{Colors.RESET}")
        print(f"{Colors.DIM}   Manually set `mcpServers.playwright.disabled = false` in {mcp_path}.{Colors.RESET}")

    print(f"\n{Colors.DIM}Restart box-agent to load the browser tools.{Colors.RESET}\n")


def cmd_install_node(version: str = DEFAULT_NODE_VERSION) -> None:
    """Install Box-Agent's self-managed Node runtime for this platform."""
    print(f"{Colors.BOLD}Box Agent · Install Node Runtime{Colors.RESET}\n")
    manager = NodeRuntimeManager()
    print(f"{Colors.DIM}Target: {manager.root}{Colors.RESET}")
    print(f"{Colors.DIM}Version: {version}{Colors.RESET}")
    print(f"{Colors.DIM}Source: official Node.js release archive + SHASUMS256.txt{Colors.RESET}\n")
    try:
        runtime = manager.install_for_current_platform(version=version)
    except KeyboardInterrupt:
        print(f"\n{Colors.YELLOW}⚠️  Interrupted.{Colors.RESET}")
        sys.exit(130)
    except NodeRuntimeInstallError as exc:
        print(f"{Colors.RED}❌ Node runtime install failed: {exc}{Colors.RESET}")
        sys.exit(1)

    print(f"{Colors.GREEN}✅ Node runtime installed.{Colors.RESET}")
    print(f"{Colors.DIM}node: {runtime.env_vars.get('BOX_AGENT_NODE')}{Colors.RESET}")
    print(f"{Colors.DIM}npm:  {runtime.env_vars.get('BOX_AGENT_NPM')}{Colors.RESET}")
    print(f"{Colors.DIM}npx:  {runtime.env_vars.get('BOX_AGENT_NPX')}{Colors.RESET}")
    print(f"\n{Colors.DIM}Restart box-agent or box-agent-acp sessions to pick up the runtime.{Colors.RESET}\n")


def _ensure_user_mcp_config() -> Path:
    """Return path to the user-writable mcp.json, copying the example if needed."""
    user_dir = state_path('config')
    user_dir.mkdir(parents=True, exist_ok=True)
    target = user_dir / "mcp.json"
    if target.exists():
        return target

    example = Config.get_bundled_config_dir() / "mcp-example.json"
    if example.exists():
        shutil.copy2(example, target)
    else:
        target.write_text('{\n    "mcpServers": {}\n}\n', encoding="utf-8")
    return target


def _enable_playwright_in_mcp(mcp_path: Path) -> None:
    """Enable Playwright and apply the managed browser timeout defaults."""
    import json

    data = json.loads(mcp_path.read_text(encoding="utf-8"))
    servers = data.setdefault("mcpServers", {})
    entry = servers.get("playwright")
    if entry is None:
        example_path = Config.get_bundled_config_dir() / "mcp-example.json"
        example = json.loads(example_path.read_text(encoding="utf-8"))
        entry = example.get("mcpServers", {}).get("playwright")
        if entry is None:
            raise RuntimeError("playwright entry missing from mcp-example.json")
        servers["playwright"] = entry

    # Migrate the previous managed default while preserving deliberate custom
    # execution timeouts. Keep the outer MCP deadline above Playwright's own
    # navigation deadline so the actionable browser error can be returned.
    if entry.get("execute_timeout") in (None, 60, 60.0):
        entry["execute_timeout"] = 45.0
    args = entry.get("args")
    if isinstance(args, list) and all(isinstance(arg, str) for arg in args):
        next_args: list[str] = []
        index = 0
        while index < len(args):
            arg = args[index]
            if arg == "--timeout-navigation":
                index += 1
                if index < len(args) and not args[index].startswith("--"):
                    index += 1
                continue
            next_args.append(arg)
            index += 1
        entry["args"] = [*next_args, "--timeout-navigation", "30000"]
    entry["disabled"] = False
    mcp_path.write_text(json.dumps(data, indent=4, ensure_ascii=False) + "\n", encoding="utf-8")


async def _quiet_cleanup():
    """终端退出时关闭沙箱，抑制异步生成器清理的噪声。"""
    # Silence the asyncgen finalization noise that anyio/mcp emits when
    # stdio_client's task group is torn down across tasks.  The handler is
    # intentionally NOT restored: asyncgen finalization happens during
    # asyncio.run() shutdown (after run_agent returns), so restoring the
    # handler here would still let the noise through.  Since this runs
    # right before process exit, swallowing late exceptions is safe.
    loop = asyncio.get_event_loop()
    loop.set_exception_handler(lambda _loop, _ctx: None)
    # Shutdown Jupyter kernel sessions
    try:
        await JupyterSandboxTool.shutdown_all()
    except Exception:
        pass


# Statuses where the run itself finished but the agent's own report says the
# task is not done. They keep exit code 0 so a caller's pipeline (set -e, &&,
# CI) carries on with whatever was delivered; only an execution error exits 1.
# Callers that must tell them apart read ``runStatus`` / ``completed`` in --json.
_UNFINISHED_REPORTED_STATUSES = frozenset({"partial", "blocked", "needs_input"})


def cli_task_run_status(
    *, ok: bool, waiting_for_user: bool, execution_result: Mapping[str, Any] | None,
) -> str:
    """Resolve ``--task`` run status; the agent's own report can only downgrade it."""
    if not ok:
        return "error"
    if waiting_for_user:
        return "waiting_for_user"
    outcome = (execution_result or {}).get("outcome")
    if outcome in _UNFINISHED_REPORTED_STATUSES:
        return str(outcome)
    return "completed"


def cli_task_exit_code(run_status: str) -> int:
    return 1 if run_status == "error" else 0


def _terminal_task_exit_code(run_status: str, stop_reason: str | None) -> int:
    if stop_reason in {"cancelled", "interrupted"}:
        return 130
    if run_status in {"waiting_for_user", "needs_input"}:
        return 2
    if run_status != "completed" or stop_reason in {"max_steps", "max_tokens"}:
        return 1
    return 0


def _execution_result_summary(execution_result: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The machine-readable verdict without bulky evidence lists."""
    if execution_result is None:
        return None
    return {
        "outcome": execution_result.get("outcome"),
        "summary": execution_result.get("summary"),
        "knownLimitations": list(execution_result.get("knownLimitations") or []),
        "questions": list(execution_result.get("questions") or []),
    }


async def _run_session_turn(session: AgentSession, **overrides: Any) -> str:
    """Render a protocol-neutral run with the existing CLI behavior."""

    user_message = overrides.pop("user_message")
    session_id = overrides.pop("session_id")
    run_id = f"run-{uuid4().hex}"
    turn_id = overrides.pop("turn_id", run_id)
    synthetic_continuation = overrides.pop("synthetic_continuation", False)
    command_invocation = overrides.pop("command_invocation", None)
    explicit_skill_invocation = overrides.pop("explicit_skill_invocation", False)
    on_result = overrides.pop("on_result", None)
    terminal_enabled = getattr(session, "_terminal_settings", None) is not None
    plan_response = getattr(session, "_terminal_plan_response", None)
    if terminal_enabled:
        from box_agent.terminal_models import ensure_terminal_request_model

        await ensure_terminal_request_model(session, model=(command_invocation or {}).get("model"))
        overrides.setdefault("require_plan_approval", session.require_plan_approval)
        overrides.setdefault("plan_approval", plan_response)
        if plan_response is not None and plan_response.get("decision") == "approved":
            overrides["force_plan_start"] = False
    log = getattr(session.agent, "session_log", None)
    start_seq = log.event_count if isinstance(log, SessionLog) else None
    options = session.build_run_options(session_id=session_id, turn_id=turn_id, **overrides)
    # 事件生产任务在 start 内创建，必须在此绑定而非在消费事件时绑定。
    with ExitStack() as scope:
        if terminal_enabled:
            from box_agent.context_control import context_run_options, observe_summary_requests
            if isinstance(log, SessionLog) and session._terminal_settings.enable_enhanced_logging:
                from box_agent.cli_turn_metrics import observe_turn_usage

                scope.enter_context(observe_turn_usage(log, session_id, turn_id))
            options = context_run_options(session, options)
            renderer = session.agent._cli_renderer
            if renderer.modern_interactive:
                scope.enter_context(observe_summary_requests(session_id, turn_id, renderer.set_summary_active))
        prepared = {"user_input": user_message} if isinstance(user_message, UserInput) else {"user_message": user_message}
        handle = await AgentService().start(
            RunRequest(run_id, session_id, **prepared,
                       command_invocation=command_invocation,
                       metadata={**({"synthetic_continuation": True} if synthetic_continuation else {}),
                                 **({"explicit_skill_invocation": True} if explicit_skill_invocation else {})}),
            session=session,
            options=options,
        )
    async with handle:
        output = getattr(session, "_terminal_output", None)

        async def event_payloads():
            from box_agent.cli_rules_panel import DenialRecorder
            from box_agent.events import PlanSnapshotEvent, ToolCallResult
            denials = DenialRecorder() if terminal_enabled and output is None else None
            async for envelope in handle.events():
                payload = envelope.payload
                if denials is not None:
                    denials.observe(payload)
                if terminal_enabled:
                    snapshot = (payload.payload if isinstance(payload, PlanSnapshotEvent)
                                else payload.raw_output if isinstance(payload, ToolCallResult) else None)
                    if isinstance(snapshot, dict) and snapshot.get("type") == "plan_snapshot":
                        approval = snapshot.get("approval") or {}
                        if approval.get("state") == "pending":
                            from box_agent.session_control import SessionService
                            session.pending_plan_approval = {**approval, "plan_id": (snapshot.get("plan") or {}).get("id")}
                            SessionService.record_metadata(session.agent.session_log, {"pending_plan_approval": session.pending_plan_approval})
                if output is not None:
                    output.event(envelope)
                yield payload

        if output is None:
            await render_agent_events(
                session.agent,
                event_payloads(),
            )
        else:
            async for _ in event_payloads():
                pass
        result = await handle.result()
        if terminal_enabled and output is None and start_seq is not None and renderer.modern_interactive:
            from box_agent.cli_turn_metrics import save_turn_record

            if renderer.last_turn_record is not None:
                await save_turn_record(session.agent, start_seq, renderer.last_turn_record,
                                       completed=result.stop_reason == StopReason.END_TURN)
        if plan_response is not None and result.error is None:
            from box_agent.session_control import SessionService
            session._terminal_plan_response = None
            session.pending_plan_approval = None
            SessionService.record_metadata(session.agent.session_log, {"pending_plan_approval": None})
        if output is not None:
            output.result(result)
            session.agent.last_stop_reason = result.stop_reason
        if on_result is not None:
            on_result(result)
        return result.final_content


async def _complete_cli_mcp_loading(session, mcp_task: asyncio.Task | None) -> None:
    if mcp_task is None:
        return
    await await_mcp_tools(mcp_task)
    if not session.config.tools.mcp.deferred_loading_enabled:
        from box_agent.agent_profiles import sync_profile_mcp_tools
        from box_agent.tools.mcp_loader import get_all_mcp_tools

        sync_profile_mcp_tools(session, get_all_mcp_tools())


async def _clear_cli_history(session: AgentSession) -> int:
    from box_agent.agent_profiles import restore_current_policy

    # 先载入候选，等历史重置成功再发布目录与批准视图。
    directories = getattr(session, "directory_permissions", None)
    async with (directories.prepare_reload() if directories is not None else nullcontext()):
        count = session.agent.clear_history()
    session._context_threshold_state = None
    await restore_current_policy(session)
    session.source_text = bind_user_source_text(session.agent.tools, "", "")
    return count


async def run_agent(
    workspace_dir: Path,
    task: str | None = None,
    initial_goal: str | None = None,
    sandbox_mode: bool = True,
    verify_api: bool = True,
    json_summary: bool = False,
    deep_think: bool = False,
    force_plan_start: bool = False,
    goal_autopilot_enabled: bool = True,
    *,
    session_id: str | None = None,
    cli_options: dict[str, Any] | None = None,
    output: Any = None,
    attachments: tuple[str, ...] = (),
    config_file: str | Path | None = None,
    pending_input: "PendingTerminalState | None" = None,
    settings_reopen=None,
    stream_input: bool = False,
    replay_history: bool = True,
    settings_reload: bool = False,
    transcript: cli_transcript.Transcript | None = None,
    usage_accumulators: dict[str, UsageAccumulator] | None = None,
) -> int:
    """Run Agent in interactive or non-interactive mode.

    Args:
        workspace_dir: Workspace directory path
        task: If provided, execute this task and exit (non-interactive mode)
        initial_goal: Optional goal objective to set before the first turn
        sandbox_mode: If True (default), enable Jupyter sandbox for Python code execution
        verify_api: If True, probe API connectivity before starting the session
        json_summary: If True in non-interactive mode, append a JSON execution summary
        deep_think: If True, enable thinking mode for the run
        force_plan_start: If True, require the next turn to publish a plan first
        goal_autopilot_enabled: If True, continue active goals in --task mode within configured budgets
        session_id: Optional logical session ID, supplied by keyword
    """
    from box_agent.cli_commands import SessionSwitch

    # 重建整套会话和计费观察器，但不跨事件循环，保留同一终端的 Python 内核。
    fresh = None
    try:
        while True:
            try:
                return await _run_agent_session(
                    workspace_dir, task=task, initial_goal=initial_goal, sandbox_mode=sandbox_mode,
                    verify_api=verify_api, json_summary=json_summary, deep_think=deep_think,
                    force_plan_start=force_plan_start, goal_autopilot_enabled=goal_autopilot_enabled,
                    session_id=session_id, cli_options=cli_options, output=output, attachments=attachments,
                    config_file=config_file, pending_input=pending_input, settings_reopen=settings_reopen,
                    stream_input=stream_input, replay_history=replay_history, transcript=transcript,
                    usage_accumulators=usage_accumulators, fresh=fresh, settings_reload=settings_reload,
                )
            except SessionSwitch as switch:
                if switch.fresh is None:
                    raise
                fresh = switch.fresh
                session_id, config_file = switch.session_id, switch.config_file
                initial_goal, force_plan_start, verify_api = None, False, False
                settings_reopen, attachments, replay_history, settings_reload = None, (), False, False
                # 仅在实际丢弃待发输入时由新屏提示数量，单独的 /retry 记录无需打断欢迎区。
                pending_input = switch.pending_input
                if pending_input and not (pending_input.queued or pending_input.attachments or pending_input.draft):
                    pending_input = None
                if transcript is not None:
                    transcript.entries.clear()
                if cli_options is not None:
                    # 运行中的选择优先于启动参数；会话授权（如 --add-dir）不跨新会话。
                    keep = {"extra_mcp_sources", "allowed_tool_rules", "disallowed_tool_rules",
                            "max_turns", "append_system_prompt"}
                    if "permission_mode" not in fresh.settings:
                        keep.add("permission_mode")
                    cli_options = {key: value for key, value in cli_options.items() if key in keep}
    finally:
        await _quiet_cleanup()


async def _run_agent_session(
    workspace_dir: Path, *, task: str | None, initial_goal: str | None, sandbox_mode: bool,
    verify_api: bool, json_summary: bool, deep_think: bool, force_plan_start: bool,
    goal_autopilot_enabled: bool, session_id: str | None, cli_options: dict[str, Any] | None,
    output: Any, attachments: tuple[str, ...], config_file: str | Path | None,
    pending_input: "PendingTerminalState | None", settings_reopen, stream_input: bool,
    replay_history: bool, transcript: cli_transcript.Transcript | None,
    usage_accumulators: dict[str, UsageAccumulator] | None, fresh: "FreshConversation | None",
    settings_reload: bool = False,
) -> int:
    session_start = datetime.now()
    # One CLI process is one agent session → one managed BrowserContext.
    # (ACP binds the key per session in ``_prompt``; CLI is a single session.)
    set_browser_session_key("cli")

    # 1. Load configuration from package directory
    config_path = Path(config_file) if config_file else Config.get_default_config_path()
    if cli_options is not None and config_file is None:
        from box_agent.terminal_auth import terminal_config_path
        config_path = terminal_config_path(config_path)

    if not config_path.exists():
        # This shouldn't happen after _ensure_user_config, but just in case
        print(f"{Colors.RED}❌ Configuration file not found: {config_path}{Colors.RESET}")
        return 1

    try:
        config = Config.from_yaml(config_path)
    except FileNotFoundError:
        print(f"{Colors.RED}❌ Error: Configuration file not found: {config_path}{Colors.RESET}")
        return 1
    except ValueError as e:
        error_msg = str(e)
        if "API Key" in error_msg or "api_key" in error_msg or "empty" in error_msg.lower():
            # First-run or unconfigured — launch interactive setup
            selected_config = run_setup_wizard(config_path)
            if selected_config is not None:
                config_path = selected_config
                # Retry loading after setup
                try:
                    config = Config.from_yaml(config_path)
                except Exception as e2:
                    print(f"{Colors.RED}❌ Error: {e2}{Colors.RESET}")
                    return 1
            else:
                return 1
        else:
            print(f"{Colors.RED}❌ Error: {e}{Colors.RESET}")
            print(f"{Colors.YELLOW}Please check: {config_path}{Colors.RESET}")
            return 1
    except Exception as e:
        print(f"{Colors.RED}❌ Error: Failed to load configuration file: {e}{Colors.RESET}")
        return 1

    terminal_settings = None
    terminal_profile = None
    from box_agent.session_control import SessionService
    from box_agent.terminal_directories import normalize_directories

    metadata = fresh.settings if fresh is not None else {}
    session_service = SessionService()
    if session_id and session_service.exists(session_id):
        previous_log = session_service.open(session_id, cwd=workspace_dir)
        try:
            metadata = session_service.metadata(previous_log)
        finally:
            previous_log.close()
    try:
        requested_directories = normalize_directories(
            (cli_options or {}).get("extra_allowed_directories", ()), workspace_dir,
        )
    except ValueError as exc:
        print(f"Invalid session directories: {exc}", file=sys.stderr)
        return 1
    non_interactive = task is not None or stream_input
    terminal_options = cli_options
    if terminal_options is None and task is None and not stream_input:
        terminal_options = {}
        if "agent" not in metadata:
            terminal_options["agent"] = "original"
        if "permission_mode" not in metadata and config.tools.permission_mode is None:
            terminal_options["permission_mode"] = "full" if config.tools.allow_full_access else "default"
    if terminal_options is not None:
        from dataclasses import replace
        from box_agent.agent_profiles import AgentProfile, AgentRegistry
        from box_agent.cli_settings import load_settings
        if (cli_options is not None and not task and not stream_input
                and _trust_dialog_available()
                and not await run_session_io(cli_trust.is_trusted, box_agent_home(), workspace_dir)):
            # 首次信任对话先于项目设置、项目代理与会话创建；拒绝即正常退出，不写任何文件。
            from box_agent.cli_commands import COMMANDS
            from box_agent.cli_input import TerminalInput
            dialog = TerminalInput(workspace=workspace_dir, history_path=state_path(".history"),
                                   commands=COMMANDS, theme="auto",
                                   todo_panel_formatter=lambda items: [])
            if not await _confirm_trust(dialog, workspace_dir):
                return 0
        # 无头档位按最终选中的模型单独校验，空字符串也应走不支持档位的提示与回落。
        settings_options = {**terminal_options, "effort": None} if non_interactive else terminal_options
        terminal_settings = load_settings(workspace_dir, session=metadata, overrides=settings_options)
        saved_profile = metadata.get("agent_profile")
        terminal_profile = (AgentProfile(**saved_profile)
                            if saved_profile is not None and not terminal_options.get("agent")
                            else AgentRegistry(workspace_dir).get(terminal_settings.agent))
        terminal_settings = load_settings(workspace_dir, session=metadata, overrides=settings_options,
                                          profile=terminal_profile.to_dict(),
                                          yaml_permission=(config_path, config.tools.permission_mode))
        terminal_settings = replace(terminal_settings, agent=terminal_profile.name)
        inherited = load_settings(workspace_dir, session=metadata, profile=terminal_profile.to_dict(),
                                  overrides={key: value for key, value in terminal_options.items()
                                             if key not in {"model", "model_profile_revision", "effort"}})
        inherited_model_selection = {
            "model": inherited.model if inherited.model is not None else config.llm.model,
            "profile_revision": inherited.model_profile_revision,
        }
        config.tools.allow_full_access = terminal_settings.permission_mode == "full"
        # 旧配置模板会自动写入 true；它只代表宿主允许，不等于用户打开终端开关。
        todo_allowed = config.tools.enable_todo
        if not todo_allowed:
            terminal_settings = replace(terminal_settings, enable_todo=False)
        config.tools.enable_todo = terminal_settings.enable_todo

    quiet = (bool(task) or stream_input) and not (terminal_settings and terminal_settings.verbose)
    # 现代输入的交互终端（与面板同一判定）在未开启 verbose 时不输出启动状态行（ui.md §4.2）。
    modern_interactive = (
        cli_options is not None and not task and not stream_input and output is None
        and cli_panels.interactive_panels()
    )
    quiet_settings_reload = modern_interactive and settings_reload
    startup_quiet = quiet or (
        modern_interactive and (quiet_settings_reload or not (terminal_settings and terminal_settings.verbose))
    )

    try:
        workspace_profile = WorkspaceRegistry().get(workspace_dir)
    except WorkspaceRegistryError as exc:
        workspace_profile = None
        print(f"{Colors.YELLOW}⚠️  Workspace config unavailable: {exc}{Colors.RESET}")
    code_workspace = bool(
        workspace_profile is not None and workspace_profile.task_type == "code"
    )
    if code_workspace and not startup_quiet:
        print(f"{Colors.GREEN}✅ Workspace type: code{Colors.RESET}")

    # 2. Initialize LLM client
    from box_agent.retry import RetryConfig as RetryConfigBase

    # Convert configuration format
    retry_config = RetryConfigBase(
        enabled=config.llm.retry.enabled,
        max_retries=config.llm.retry.max_retries,
        initial_delay=config.llm.retry.initial_delay,
        max_delay=config.llm.retry.max_delay,
        exponential_base=config.llm.retry.exponential_base,
        retryable_exceptions=(Exception,),
    )

    # Create retry callback function to display retry information in terminal
    retry_indicator = _RetryIndicator()

    def on_retry(exception: Exception, attempt: int):
        """Retry callback function to display retry information"""
        if modern_interactive and retry_indicator.invalidate is not None:
            # 现代交互终端在指示行显示重试，不在会话区另打印重试行（ui.md §4.5）。
            return
        from box_agent.payload_privacy import redact_diagnostic_text
        from box_agent.terminal_utilities import strip_terminal_controls

        stream = sys.stderr if task is not None or stream_input or output is not None else sys.stdout
        reason = redact_diagnostic_text(strip_terminal_controls(str(exception))) or type(exception).__name__
        print(f"\n{Colors.BRIGHT_YELLOW}⚠️  LLM call failed (attempt {attempt}): {reason}{Colors.RESET}", file=stream)
        next_delay = retry_config.calculate_delay(attempt - 1)
        print(f"{Colors.DIM}   Retrying in {next_delay:.1f}s (attempt {attempt + 1})...{Colors.RESET}", file=stream)

    def on_retry_scheduled(exception: Exception, attempt: int, maximum: int, delay: float):
        """重试已排定：指示行换为重试行并按秒倒数（ui.md §4.5）。"""

        if modern_interactive and retry_indicator.invalidate is not None:
            retry_indicator.schedule(exception, attempt, maximum, delay)

    # Convert provider string to LLMProvider enum
    provider = LLMProvider.ANTHROPIC if config.llm.provider.lower() == "anthropic" else LLMProvider.OPENAI

    owned_clients = []
    session_log = None
    terminal_runtime = None
    memory_log_scope = ExitStack()

    def _new_client(**kwargs):
        kwargs.setdefault("context_window", config.llm.context_window)
        client = build_llm_client(**kwargs)
        owned_clients.append(client)
        return client

    try:
        if quiet:
            memory_log_scope.enter_context(warnings.catch_warnings())
            warnings.simplefilter("ignore")
            root_logger = logging.getLogger()
            previous_level = root_logger.level
            root_logger.setLevel(logging.WARNING)
            memory_log_scope.callback(root_logger.setLevel, previous_level)
            memory_log_scope.enter_context(quiet_mcp_output())
        memory_log_scope.enter_context(_skill_scratch_file_logging())
        if task is None and not stream_input and output is None:
            memory_log_scope.enter_context(_permission_file_logging())
            memory_log_scope.enter_context(_quiet_file_logging("box_agent.core.compaction", "compaction"))
        if config.agent.enable_memory:
            memory_log_scope.enter_context(_memory_file_logging())
        llm_client = _new_client(
            client_factory=LLMClient,
            api_key=config.llm.api_key,
            provider=provider,
            api_base=config.llm.api_base,
            model=config.llm.model,
            retry_config=retry_config if config.llm.retry.enabled else None,
            max_output_tokens=config.llm.max_output_tokens,
            max_request_body_bytes=config.llm.max_request_body_bytes,
            auth_file=config.llm.auth_file,
            timeout=config.llm.timeout,
            reasoning_effort_when_disabled=config.llm.reasoning_effort_when_disabled,
            image_input=config.llm.image_input,
        )

        # Set retry callback
        if config.llm.retry.enabled:
            llm_client.retry_callback = on_retry
            llm_client.retry_scheduled_callback = on_retry_scheduled
            if not startup_quiet:
                print(f"{Colors.GREEN}✅ LLM retry mechanism enabled (max {config.llm.retry.max_retries} retries){Colors.RESET}")

        # 2.5 Verify API connectivity with a lightweight test call (no retry)
        if verify_api and terminal_settings is None:
            if not quiet:
                print(f"{Colors.DIM}Verifying API connection...{Colors.RESET}", end=" ", flush=True)
            try:
                from box_agent.retry import RetryConfig as VerifyRetryConfig
                # Use a temporary client with retry disabled to avoid long waits
                _verify_client = _new_client(
                    client_factory=LLMClient,
                    api_key=config.llm.api_key,
                    provider=provider,
                    api_base=config.llm.api_base,
                    model=config.llm.model,
                    retry_config=VerifyRetryConfig(enabled=False),
                    max_output_tokens=config.llm.max_output_tokens,
                    max_request_body_bytes=config.llm.max_request_body_bytes,
                    auth_file=config.llm.auth_file,
                    timeout=config.llm.timeout,
                    reasoning_effort_when_disabled=config.llm.reasoning_effort_when_disabled,
                )
                await _probe_llm_api(_verify_client)
                if not quiet:
                    print(f"{Colors.GREEN}OK{Colors.RESET}")
            except Exception as e:
                err_str = str(e)
                print(f"{Colors.RED}FAILED{Colors.RESET}")
                print(f"\n{Colors.RED}❌ API connection failed: {err_str}{Colors.RESET}")
                print()
                print(f"{Colors.DIM}  api_key:    {config.llm.api_key[:8]}...{Colors.RESET}")
                print(f"{Colors.DIM}  api_base:   {config.llm.api_base}{Colors.RESET}")
                print(f"{Colors.DIM}  provider:   {config.llm.provider}{Colors.RESET}")
                print(f"{Colors.DIM}  model:      {config.llm.model}{Colors.RESET}")
                print()
                if task:
                    print(f"{Colors.YELLOW}Use `--no-verify-api` to skip the startup probe when you expect the first LLM call to handle connectivity.{Colors.RESET}")
                    return 1
                # Offer to re-run setup wizard
                try:
                    answer = input(f"{Colors.BRIGHT_CYAN}Would you like to reconfigure? [Y/n]: {Colors.RESET}").strip().lower()
                except (EOFError, KeyboardInterrupt):
                    print()
                    return 1
                if answer in ("", "y", "yes"):
                    selected_config = run_setup_wizard(config_path)
                    if selected_config is not None:
                        config_path = selected_config
                        # Retry loading config and verifying
                        try:
                            config = Config.from_yaml(config_path)
                            provider = LLMProvider.ANTHROPIC if config.llm.provider.lower() == "anthropic" else LLMProvider.OPENAI
                            llm_client = _new_client(
                                client_factory=LLMClient,
                                api_key=config.llm.api_key,
                                provider=provider,
                                api_base=config.llm.api_base,
                                model=config.llm.model,
                                retry_config=retry_config if config.llm.retry.enabled else None,
                                max_output_tokens=config.llm.max_output_tokens,
                                max_request_body_bytes=config.llm.max_request_body_bytes,
                                auth_file=config.llm.auth_file,
                                timeout=config.llm.timeout,
                                reasoning_effort_when_disabled=config.llm.reasoning_effort_when_disabled,
                            )
                            if config.llm.retry.enabled:
                                llm_client.retry_callback = on_retry
                                llm_client.retry_scheduled_callback = on_retry_scheduled
                            print(f"{Colors.DIM}Verifying API connection...{Colors.RESET}", end=" ", flush=True)
                            _verify_client2 = _new_client(
                                client_factory=LLMClient,
                                api_key=config.llm.api_key,
                                provider=provider,
                                api_base=config.llm.api_base,
                                model=config.llm.model,
                                retry_config=VerifyRetryConfig(enabled=False),
                                max_output_tokens=config.llm.max_output_tokens,
                                max_request_body_bytes=config.llm.max_request_body_bytes,
                                auth_file=config.llm.auth_file,
                                timeout=config.llm.timeout,
                                reasoning_effort_when_disabled=config.llm.reasoning_effort_when_disabled,
                            )
                            await _probe_llm_api(_verify_client2)
                            print(f"{Colors.GREEN}OK{Colors.RESET}")
                        except Exception as e2:
                            print(f"{Colors.RED}FAILED{Colors.RESET}")
                            print(f"\n{Colors.RED}❌ API connection still failed: {e2}{Colors.RESET}")
                            print(f"{Colors.YELLOW}Please check your configuration: {config_path}{Colors.RESET}")
                            return 1
                    else:
                        return 1
                else:
                    return 1
        elif not verify_api and not startup_quiet:
            print(f"{Colors.DIM}Skipping startup API verification (--no-verify-api).{Colors.RESET}")

        if cli_options is not None and cli_options.get("max_turns") is not None:
            config.agent.max_steps = cli_options["max_turns"]

        if terminal_settings is not None:
            from box_agent.llm.llm_wrapper import SessionBoundLLM
            llm_client = SessionBoundLLM(llm_client)

        # The CLI owns connectivity and UI; Session plugins prepare capabilities.
        allow_full_access = config.tools.allow_full_access
        cli_env_context = build_cli_env_context()
        logical_session_id = (session_id or "").strip() or f"cli-{uuid4().hex}"
        legacy_goal_file = not bool((session_id or "").strip())
        from box_agent.session_control import SessionService
        session_open = SessionService(default_session_root()).open_or_create(
            logical_session_id,
            cwd=workspace_dir, origin="cli", prepare_resume=False,
        )
        session_log = session_open.log
        if settings_reopen is not None:
            settings_reopen.check_metadata(session_log)
        try:
            latest_metadata = session_service.metadata(session_log)
            extra_allowed_directories = normalize_directories(
                [*normalize_directories(latest_metadata.get("extra_allowed_directories", []), workspace_dir),
                 *requested_directories], workspace_dir,
            )
        except ValueError as exc:
            print(f"Invalid session directories: {exc}", file=sys.stderr)
            return 1
        if terminal_settings is not None:
            from box_agent.terminal_extensions import ExtensionRegistry
            extensions = ExtensionRegistry(workspace_dir)
            terminal_runtime = extensions.create_runtime()
        def quiet_output(message: str = "") -> None:
            pass

        def quiet_warning(message: str = "") -> None:
            # 调用时解析 stderr：现代交互循环里 patch_stdout 会替换 sys.stderr。
            print(message, file=sys.stderr)

        from functools import partial
        quiet_output.warning = quiet_warning
        session_options = SessionOptions(
            profile="cli", workspace_dir=workspace_dir, sandbox_mode=sandbox_mode,
            resume_session_log=session_open.resumed,
            code_checkpoints=not non_interactive,
            non_interactive=non_interactive,
            auto_resolve_decisions=non_interactive,
            session_mode="code_agent" if code_workspace else None,
            shell_python_path=resolve_cli_shell_python(),
            extra_allowed_directories=extra_allowed_directories,
            extra_mcp_sources=tuple((cli_options or {}).get("extra_mcp_sources", ())),
            allowed_tool_rules=tuple((cli_options or {}).get("allowed_tool_rules", ())),
            disallowed_tool_rules=tuple((cli_options or {}).get("disallowed_tool_rules", ())),
            permission_mode={"full": "full_access", "acceptEdits": "default"}.get(
                terminal_settings.permission_mode, terminal_settings.permission_mode,
            ) if terminal_settings else None,
            state={"project_service_snapshot": (cli_options or {}).get("project_service_snapshot")},
        )
        # 只让本次初始化及其后台 MCP 加载继承静默；后续显式操作照常报告。
        with quiet_mcp_output() if quiet_settings_reload else nullcontext():
            agent_session = await AgentSession.open(
                config=config, agent_factory=Agent,
                **({"runtime": terminal_runtime} if terminal_runtime is not None else {}),
                options=session_options,
                host=HostBindings(
                    llm_client=llm_client, session_log=session_log,
                    prompt_suffix=(
                        "Combine acceptance checks into the smallest set needed to verify key criteria. "
                        "Run all tests explicitly required by the user or project and any necessary safety checks. "
                        "Reuse valid passing evidence when the relevant inputs and behavior are unchanged. "
                        "Before a follow-up check, identify the acceptance criterion it serves and the specific failure, "
                        "missing necessary evidence, or relevant change that warrants it. Limit the check to the affected "
                        "behavior or evidence gap. Do not repeat CLI or browser checks, screenshots, file reads, or reviews "
                        "just for extra confidence, even in a different form. Once key, explicitly required, and safety "
                        "checks pass, proceed directly to delivery instead of looking for minor or cosmetic defects "
                        "or adding unrequested polish."
                        if terminal_settings and terminal_settings.reduce_test_tasks else None
                    ),
                    base_tools_factory=partial(initialize_base_tools, quiet=True) if startup_quiet else initialize_base_tools,
                    workspace_tools_factory=add_workspace_tools,
                    output=quiet_output if startup_quiet else print,
                ),
                thinking_enabled=deep_think, env_context=cli_env_context,
                session_id=logical_session_id,
                force_plan_start=force_plan_start,
            )
        try:
            from box_agent.session_log import run_session_write
            await run_session_write(session_log, session_service.record_metadata, session_log,
                                    {"extra_allowed_directories": list(extra_allowed_directories)})
            agent_session.permission_mode = "full" if allow_full_access else "default"
            manager = agent_session.agent.mcp_tool_exposure
            if manager is not None and session_options.disallowed_tool_rules:
                base_filter = manager.model_tool_filter

                def allowed_mcp_tool(tool):
                    return (
                        not tool_is_hidden(tool, session_options.disallowed_tool_rules)
                        and (base_filter is None or base_filter(tool))
                    )

                manager.model_tool_filter = allowed_mcp_tool
                search = agent_session.agent.tools.get("tool_search")
                if search is not None:
                    search.model_tool_filter = allowed_mcp_tool
            if terminal_settings is not None:
                from box_agent.agent_profiles import apply_agent_profile, set_permission_mode, set_execution_profile, validate_permission_mode
                from box_agent.context_control import configure_context
                from box_agent.terminal_models import (
                    ModelCatalogUnavailable, current_effort, ensure_context_window, ensure_effort_catalog,
                    RACCOON_ROUTE_DISABLED, prepare_model_selection, raccoon_model_blocked, set_effort,
                )
                from box_agent.cli_renderer import TerminalRenderer

                await extensions.bind_skills(agent_session)
                agent_session.session_llm = llm_client
                agent_session._terminal_base_client = llm_client._delegate
                agent_session._terminal_settings = terminal_settings
                agent_session._terminal_todo_allowed = todo_allowed
                agent_session._terminal_started_with_full_permissions = (
                    terminal_settings.permission_mode == "full"
                    and (terminal_options.get("permission_mode") == "full"
                         or config.tools.permission_mode == "full"
                         or metadata.get("permission_mode") == "full")
                )
                agent_session._terminal_output = output
                agent_session.pending_plan_approval = metadata.get("pending_plan_approval")
                if terminal_options.get("approve_plan"):
                    if agent_session.pending_plan_approval is None:
                        raise ValueError("--approve-plan requires a resumed session with a pending plan")
                    agent_session._terminal_plan_response = {
                        "decision": "approved", "source": "terminal_flag",
                        "request_id": agent_session.pending_plan_approval.get("request_id"),
                        "plan_id": agent_session.pending_plan_approval.get("plan_id"),
                    }
                validate_permission_mode(agent_session, terminal_settings.permission_mode)
                model_reset = bool(metadata.get("model_reset_pending"))
                requested_effort = terminal_options.get("effort")
                explicit_effort = requested_effort is not None
                if non_interactive:
                    # 不继承用户、项目、Agent 或恢复会话中保存的档位。
                    terminal_settings = replace(terminal_settings, effort=None)
                model_selector = terminal_options.get("model") is not None
                profile_selector = terminal_options.get("model_profile_revision") is not None
                saved_effort = terminal_settings.effort
                effort_applied = False
                effort_fallback = False
                catalog_failed = False
                if terminal_settings.model is not None or terminal_settings.model_profile_revision is not None:
                    prepared = await prepare_model_selection(
                        agent_session, None if profile_selector and not model_selector else terminal_settings.model,
                        profile_revision=terminal_settings.model_profile_revision,
                        effort=None if non_interactive else requested_effort,
                        effort_explicit=explicit_effort and not non_interactive, model_explicit=model_selector,
                        previous_selection=inherited_model_selection,
                        restoring_interactive=not non_interactive and not model_selector and not profile_selector,
                    )
                    try:
                        receipt = prepared.commit()
                    finally:
                        await prepared.aclose()
                    terminal_settings = replace(terminal_settings, model=receipt["model"],
                        model_profile_revision=receipt["profile_revision"])
                    effort_applied = explicit_effort and not non_interactive
                if non_interactive and (explicit_effort or not deep_think):
                    try:
                        await ensure_effort_catalog(agent_session)
                    except ModelCatalogUnavailable:
                        if raccoon_model_blocked(agent_session):
                            raise ValueError(RACCOON_ROUTE_DISABLED)
                        if explicit_effort and requested_effort != "default":
                            raise
                        catalog_failed = True
                    # 本地档案可能早于在线目录；在提示和首个请求前复用上下文窗口所需的那次刷新。
                    await ensure_context_window(agent_session, fetch=not catalog_failed)
                    if raccoon_model_blocked(agent_session):
                        raise ValueError(RACCOON_ROUTE_DISABLED)
                    result = set_effort(
                        agent_session, requested_effort if explicit_effort else "default",
                        warn_unsupported=lambda message: print(message, file=sys.stderr, flush=True),
                    )
                    effort_applied = True
                    effort_fallback = result["effort"] == "default"
                    if explicit_effort and not effort_fallback:
                        terminal_settings = replace(terminal_settings, effort=result["effort"])
                if explicit_effort and not effort_applied:
                    # 命令行显式传入的档位：当前模型不支持时照旧报错退出。
                    if terminal_options["effort"] != "default":
                        await ensure_effort_catalog(agent_session)
                    set_effort(agent_session, terminal_options["effort"])
                    effort_applied = True
                if saved_effort and not effort_applied:
                    # 恢复偏好时，目录暂时不可用不能阻断启动；显式 --effort 仍严格校验。
                    try:
                        if saved_effort != "default":
                            await ensure_effort_catalog(agent_session)
                    except ModelCatalogUnavailable:
                        print("Model catalog unavailable; using provider default for the saved effort.")
                        catalog_failed = True
                        effort_fallback = True
                    else:
                        effort_fallback = not _apply_startup_effort(agent_session, saved_effort)
                    if effort_fallback:
                        terminal_settings = replace(terminal_settings, effort=None)
                if (cli_options is not None and not non_interactive and not explicit_effort
                        and not deep_think and (not saved_effort or effort_fallback)):
                    set_effort(agent_session, "default")
                if saved_effort and not effort_fallback:
                    # 已保存的 level_N 按当前路由还原到实际会话，状态栏和重开元数据保留终端名称。
                    terminal_settings = replace(terminal_settings, effort=current_effort(agent_session))
                if not non_interactive or not effort_applied:
                    # 先识别目录中的正式名和网关默认模型，不能向被禁用的模型发送连通性探测。
                    await ensure_context_window(agent_session, fetch=not catalog_failed)
                blocked = raccoon_model_blocked(agent_session)
                if blocked and (non_interactive or model_selector or profile_selector):
                    raise ValueError(RACCOON_ROUTE_DISABLED)
                if verify_api and not blocked:
                    if not startup_quiet:
                        print("Verifying the selected model...", end=" ", flush=True)
                    await _probe_llm_api(agent_session.agent.llm)
                    if not startup_quiet:
                        print("OK")
                await set_permission_mode(agent_session, terminal_settings.permission_mode,
                                          interactive_terminal=not non_interactive)
                agent_session.force_plan_start = agent_session.force_plan_start or force_plan_start
                agent_session._profile_additional_instructions = terminal_options.get("append_system_prompt") or ""
                await apply_agent_profile(agent_session, terminal_profile, apply_permissions=False, apply_execution=False)
                set_execution_profile(agent_session, terminal_settings.execution_profile)
                configure_context(agent_session, auto_compact=terminal_settings.auto_compact,
                                  compact_mode=terminal_settings.compact_mode,
                                  compact_threshold=terminal_settings.compact_threshold,
                                  token_budget=terminal_settings.token_budget)
                resolved_metadata = terminal_settings.to_dict()
                # 这些开关以当前配置为准，不进入会话快照。
                resolved_metadata.pop("enable_enhanced_logging")
                resolved_metadata.pop("reduce_test_tasks")
                resolved_metadata.pop("conservative_compaction_reserve")
                if model_reset:
                    resolved_metadata["model_reset_pending"] = False
                if (effort_fallback or (non_interactive and not explicit_effort)) and not model_reset:
                    # 无头默认和交互回落只影响本次运行，不覆盖用户或恢复会话的档位。
                    resolved_metadata.pop("effort", None)
                if settings_reopen is None:
                    session_service.record_metadata(session_log, resolved_metadata)
                else:
                    settings_reopen.record_metadata(session_log, resolved_metadata)
                agent_session._terminal_settings = terminal_settings
                agent_session.agent._cli_renderer = TerminalRenderer(
                    verbose=terminal_settings.verbose,
                    modern_interactive=modern_interactive,
                    theme=terminal_settings.theme,
                    transcript=transcript,
                    model_name=lambda: agent_session.config.llm.model,
                    compaction_summary=lambda event: _read_compaction_summary(agent_session, event),
                )
                if output is not None:
                    output.start(session_id=logical_session_id, workspace=str(workspace_dir),
                                 agent=terminal_settings.agent, model=agent_session.config.llm.model)
            resources = agent_session.plugin_session.resources
            tools = resources.tools
            if fresh is not None and fresh.sandbox_id:
                for tool in tools:
                    if isinstance(tool, JupyterSandboxTool):
                        tool.resume_kernel(fresh.sandbox_id)
            memory_mgr = resources.memory_manager
            memory_extractor = agent_session.memory_extractor
            skill_loader = agent_session.skill_loader
            mcp_task = resources.mcp_task
            grant_store = agent_session.grant_store
            if not startup_quiet and not allow_full_access:
                print(f"{Colors.YELLOW}🔒 Safety mode: tools restricted to workspace ({workspace_dir}){Colors.RESET}")
            if non_interactive and not startup_quiet:
                print(f"{Colors.YELLOW}🔒 Non-interactive mode: commands requiring safety approval will be rejected{Colors.RESET}")
            if skill_loader and not startup_quiet:
                print(f"{Colors.GREEN}✅ {len(skill_loader.loaded_skills)} skills available (injected per-turn via keyword filter){Colors.RESET}")
            if sandbox_mode and not startup_quiet:
                print(f"{Colors.GREEN}✅ Sandbox mode enabled with execute_code tool{Colors.RESET}")
            if cli_env_context is not None and not startup_quiet:
                print(f"{Colors.GREEN}✅ Loaded CLI environment context{Colors.RESET}")
            if agent_session.memory_block and not startup_quiet:
                print(f"{Colors.GREEN}✅ Loaded memory context{Colors.RESET}")
            agent = agent_session.agent

            agent_session.source_text = bind_user_source_text(agent.tools, "", "")
            if not startup_quiet:
                print(f"{Colors.DIM}Session: {logical_session_id}{Colors.RESET}")
            restored_goal = agent.goal
            if legacy_goal_file and not session_open.resumed:
                restored_goal = _restore_cli_goal(agent, workspace_dir)
                if restored_goal is not None:
                    session_log.append("goal/change", {"goal": goal_payload(agent.goal)})
                    session_log.flush()

            def _save_cli_goal() -> None:
                if legacy_goal_file:
                    _save_goal_state(workspace_dir, agent.goal)

            if initial_goal and initial_goal.strip():
                restored_goal = agent.set_goal(initial_goal)
                _save_cli_goal()

            # Wire CLI permission negotiator (parity with ACP in-band negotiation)
            if grant_store is not None and not non_interactive:
                from box_agent.cli_permissions import CLIPermissionNegotiator

                async def _set_cli_permission_mode(mode: str) -> None:
                    from box_agent.agent_profiles import set_permission_mode as apply_permission_mode

                    try:
                        await apply_permission_mode(agent_session, mode, interactive_terminal=True)
                    except Exception as exc:
                        cli_renderer = getattr(agent, "_cli_renderer", None)
                        if cli_renderer is not None and hasattr(cli_renderer, "_render_error_lines"):
                            cli_renderer._render_error_lines(str(exc))
                        else:
                            print(f"Error: {exc}")
                        raise

                agent.set_permission_negotiator(
                    CLIPermissionNegotiator(
                        grant_store,
                        permission_mode=lambda: getattr(agent_session, "permission_mode", "default"),
                        set_permission_mode=_set_cli_permission_mode,
                        theme=getattr(getattr(agent, "_cli_renderer", None), "theme", "auto"),
                    )
                )

            # Wire memory extractor
            if memory_extractor:
                agent.set_memory_extractor(memory_extractor)

            # Wire memory promotion negotiator (interactive prompts).
            # Non-interactive `--task` mode skips it to avoid blocking on stdin.
            if uses_local_memory(memory_mgr) and agent_session.config.agent.memory_promotion_proposal_enabled and not task and not stream_input:
                from box_agent.cli_memory_proposal import CLIMemoryProposalNegotiator
                agent.set_memory_proposal_negotiator(CLIMemoryProposalNegotiator(memory_mgr))

            def _set_agent_system_prompt(system_prompt: str) -> None:
                agent.set_system_prompt(system_prompt, preserve_child_prompt=True)

            def _sync_cli_cache_fingerprint_context() -> None:
                sync_skill_cache_fingerprint_context(
                    agent.cache_fingerprint_context,
                    matched_skill_names=(
                        agent_session.skill_selector.matched_skill_names
                        if agent_session.skill_selector is not None
                        else None
                    ),
                    preloaded_skill_names=(),
                )

            def _apply_skill_filter(user_input: str) -> tuple[str, ...]:
                if agent_session.skill_selector is None:
                    _sync_cli_cache_fingerprint_context()
                    return ()
                update_catalog = getattr(agent, "update_skill_catalog", None)
                if callable(update_catalog):
                    update_catalog(agent_session.skill_selector, user_input, refresh=False)
                else:
                    new_prompt = agent_session.skill_selector.update(user_input, refresh=False)
                    if new_prompt is not None:
                        _set_agent_system_prompt(new_prompt)
                _sync_cli_cache_fingerprint_context()
                return agent_session.skill_selector.matched_skill_names

            async def _select_cli_skills(user_input: str) -> None:
                if agent_session.skill_loader is not None:
                    await agent_session.skill_loader.areload()
                explicit = resolve_explicit_skill_invocation(agent_session.skill_loader, user_input)
                if explicit is not None and terminal_settings is not None:
                    from box_agent.agent_profiles import assert_profile_skill_allowed
                    assert_profile_skill_allowed(agent_session, explicit.name)
                agent_session.explicitly_allowed_skill_names.clear()
                if explicit is not None:
                    agent_session.explicitly_allowed_skill_names.add(explicit.name)
                if agent.skill_runtime is not None:
                    agent.skill_runtime.select((explicit.name,) if explicit else ())
                _sync_cli_cache_fingerprint_context()

            # Diagnostics and kernel runs use the same logical Session identity.
            trace_session_id = logical_session_id
            try:
                trace_writer = SessionTraceWriter(session_id=trace_session_id, acp_session_id="")
            except Exception:
                # Invalid diagnostic paths must not prevent an otherwise valid run.
                # Keep a disabled context so an enclosing caller's trace stays isolated.
                trace_writer = SessionTraceWriter(
                    session_id=trace_session_id, acp_session_id="",
                    trace_dir=workspace_dir, enabled=False,
                )
            trace_writer.write(
                "session.start",
                data={
                    "entrypoint": "cli",
                    "workspace": str(workspace_dir),
                    "session_mode": "code_agent" if code_workspace else "general",
                    "model": agent_session.config.llm.model,
                    "context_window": agent_session.config.llm.context_window,
                    "max_output_tokens": agent_session.config.llm.max_output_tokens,
                    "context_token_limit": agent_session.config.llm.context_token_limit,
                },
            )

            # 8. Display welcome information
            if not task and not stream_input and output is None:
                if cli_options is None:
                    print_banner()
                    print_session_info(agent, workspace_dir, agent_session.config.llm.model)
                if restored_goal is not None and not startup_quiet:
                    print(f"{Colors.DIM}Loaded workspace goal: {restored_goal.status} — {restored_goal.objective}{Colors.RESET}\n")

            # 8.5 Non-interactive mode: execute task and exit
            if task or stream_input:
                exit_code = 1
                seen_input = False
                while True:
                    if stream_input:
                        line = await asyncio.to_thread(sys.stdin.readline)
                        if not line:
                            if not seen_input:
                                message = "--print needs a prompt or piped input"
                                print(message, file=sys.stderr)
                                output.error(message)
                                output.input_error_reported = True
                            else:
                                output.stream_input_done = True
                            return exit_code
                        if not line.strip():
                            continue
                        try:
                            task = _parse_stream_input(line)
                        except ValueError as exc:
                            output.error(str(exc))
                            output.stream_input_done = True
                            return 1
                        seen_input = True
                    if not quiet:
                        print(f"\n{Colors.BRIGHT_BLUE}Agent{Colors.RESET} {Colors.DIM}›{Colors.RESET} {Colors.DIM}Executing task...{Colors.RESET}\n")
                    # Block on MCP only when user is actually about to run
                    await _complete_cli_mcp_loading(agent_session, mcp_task)
                    await _select_cli_skills(task)
                    _apply_skill_filter(task)
                    agent_session.source_text = bind_user_source_text(
                        agent.tools, agent_session.source_text, task,
                    )
                    ok = True
                    error: str | None = None
                    final_content = ""
                    # Last report_execution_result across this task's turns
                    # (goal continuations included): the model's own verdict.
                    reported: dict[str, Any] = {}

                    def _keep_execution_result(result: Any) -> None:
                        if result.execution_result is not None:
                            reported["value"] = dict(result.execution_result)

                    auto_enabled = (
                        goal_autopilot_enabled
                        and agent_session.config.agent.goal_autopilot_enabled
                        and agent_session.config.agent.goal_autopilot_max_turns > 0
                    )
                    auto_started = perf_counter()
                    autopilot = GoalAutopilotController(
                        started_at=auto_started,
                        max_turns=agent_session.config.agent.goal_autopilot_max_turns,
                        max_seconds=agent_session.config.agent.goal_autopilot_max_seconds,
                        no_progress_limit=agent_session.config.agent.goal_autopilot_no_progress_turns,
                    )
                    try:
                        with _cli_traced_turn(
                            trace_writer, content=task,
                            desktop=agent_session.config.agent.memory_backend_type == "desktop",
                        ) as traced_turn:
                            async with memory_user_turn(
                                agent_session, user_text=task, session_id=logical_session_id,
                                turn_id=traced_turn.turn_id,
                            ):
                                if terminal_settings is not None:
                                    from box_agent.cli_input import prepare_input
                                    task_input = prepare_input(task, workspace_dir, attachments,
                                        extra_allowed_directories=agent_session.agent._input_allowed_directories,
                                        allow_missing_inline_files=True)
                                else:
                                    task_input = task
                                final_content = await _run_session_turn(
                                    agent_session,
                                    user_message=task_input,
                                    session_id=logical_session_id,
                                    turn_id=traced_turn.turn_id,
                                    force_plan_start=agent_session.force_plan_start,
                                    current_turn_text=task,
                                    on_result=_keep_execution_result,
                                )
                                while (auto_enabled and not agent_session.pending_plan_approval
                                       and should_continue_goal_autopilot(agent, agent.last_stop_reason)):
                                    if autopilot.budget_exhausted_at(perf_counter()):
                                        break
                                    if agent.goal is None:
                                        break
                                    autopilot.begin_continuation()
                                    if not quiet:
                                        print(
                                            f"\n{Colors.DIM}Goal autopilot continuing "
                                            f"{autopilot.continuations}/{agent_session.config.agent.goal_autopilot_max_turns}...{Colors.RESET}\n"
                                        )
                                    continuation = goal_autopilot_prompt(
                                        agent.goal,
                                        autopilot.continuations,
                                        agent_session.config.agent.goal_autopilot_max_turns,
                                    )
                                    before_signature = goal_autopilot_progress_signature(agent.goal)
                                    final_content = await _run_session_turn(
                                        agent_session, user_message=continuation,
                                        session_id=logical_session_id,
                                        turn_id=traced_turn.turn_id,
                                        synthetic_continuation=True,
                                        on_result=_keep_execution_result,
                                    )
                                    after_signature = goal_autopilot_progress_signature(agent.goal)
                                    if should_continue_goal_autopilot(agent, agent.last_stop_reason):
                                        if autopilot.record_progress(before_signature, after_signature):
                                            break
                            traced_turn.content = final_content
                            traced_turn.stop_reason = agent.last_stop_reason
                        if agent.last_stop_reason == StopReason.ERROR.value:
                            ok = False
                            error = final_content.strip() or "Agent execution failed."
                    except Exception as e:
                        ok = False
                        error = str(e)
                        print(f"\n{Colors.RED}❌ Error: {e}{Colors.RESET}")
                    finally:
                        if autopilot.budget_exhausted and agent.goal is not None and agent.goal.status == "active":
                            print(
                                f"\n{Colors.YELLOW}⚠️  Goal autopilot stopped after "
                                f"{autopilot.continuations} continuation(s); goal remains active.{Colors.RESET}"
                            )
                        if autopilot.no_progress_exhausted and agent.goal is not None and agent.goal.status == "active":
                            print(
                                f"\n{Colors.YELLOW}⚠️  Goal autopilot stopped after "
                                f"{autopilot.no_progress_turns} continuation(s) without recorded goal progress.{Colors.RESET}"
                            )
                        _save_cli_goal()
                        if agent_session.skill_scratch_dir is not None:
                            try:
                                await acleanup_skill_scratch_dir(agent_session.skill_scratch_dir)
                            except Exception as cleanup_error:
                                print(
                                    f"{Colors.YELLOW}⚠️  Failed to clean Skill scratch: "
                                    f"{cleanup_error}{Colors.RESET}",
                                    file=sys.stderr,
                                )
                        if not quiet:
                            print_stats(agent, session_start)
                        if agent.last_stop_reason == StopReason.WAITING_FOR_USER.value:
                            print(
                                f"\n{Colors.YELLOW}⚠️  Task paused waiting for user input; nothing more "
                                f"will run unattended. Answer with: box-agent --resume "
                                f"{logical_session_id} --task \"<your answer>\"{Colors.RESET}",
                                file=sys.stderr,
                            )
                        execution_result = reported.get("value")
                        run_status = cli_task_run_status(
                            ok=ok,
                            waiting_for_user=agent.last_stop_reason == StopReason.WAITING_FOR_USER.value,
                            execution_result=execution_result,
                        )
                        if terminal_settings is not None:
                            if ok and agent_session.pending_plan_approval is not None:
                                run_status = "waiting_for_user"
                                print(f"Plan awaits approval: box-agent --resume {logical_session_id} "
                                      '--approve-plan -p "execute the approved plan"', file=sys.stderr)
                            elif agent.last_stop_reason in {"max_steps", "max_tokens"}:
                                run_status = "incomplete"
                            elif agent.last_stop_reason in {"cancelled", "interrupted"}:
                                run_status = agent.last_stop_reason
                            if output is not None:
                                output.task_summary = {
                                    "ok": ok, "runStatus": run_status, "task_status": run_status,
                                    "completed": _terminal_task_exit_code(run_status, agent.last_stop_reason) == 0,
                                    "executionResult": _execution_result_summary(execution_result),
                                    "workspace": str(workspace_dir), "goal": goal_payload(agent.goal),
                                    "pending_plan_approval": agent_session.pending_plan_approval,
                                }
                        if run_status in _UNFINISHED_REPORTED_STATUSES:
                            summary = str((execution_result or {}).get("summary") or "").strip()
                            print(
                                f"\n{Colors.YELLOW}⚠️  The agent reported this task as "
                                f"{run_status}, not completed"
                                + (f": {summary}" if summary else ".")
                                + f"{Colors.RESET}",
                                file=sys.stderr,
                            )
                        if json_summary and output is None:
                            _json_print({
                                "ok": ok,
                                "error": error,
                                "runStatus": run_status,
                                "completed": run_status == "completed",
                                "executionResult": _execution_result_summary(execution_result),
                                "workspace": str(workspace_dir),
                                "task": task,
                                "goal": goal_payload(agent.goal),
                                "goalAutopilot": {
                                    "enabled": auto_enabled,
                                    "continuations": autopilot.continuations,
                                    "budgetExhausted": autopilot.budget_exhausted,
                                    "noProgressExhausted": autopilot.no_progress_exhausted,
                                    "noProgressTurns": autopilot.no_progress_turns,
                                    "lastStopReason": agent.last_stop_reason,
                                },
                                "stats": _session_stats(agent, session_start),
                            })

                    exit_code = (_terminal_task_exit_code(run_status, agent.last_stop_reason)
                                 if terminal_settings is not None else cli_task_exit_code(run_status))
                    if not stream_input:
                        return exit_code
                    output.finish_turn(exit_code=exit_code)

            if cli_options is not None:
                return await _run_interactive_terminal(
                    agent_session, workspace_dir=workspace_dir, config_path=config_path,
                    settings=terminal_settings, session_id=logical_session_id,
                    trace_writer=trace_writer, session_start=session_start,
                    select_skills=_select_cli_skills, filter_skills=_apply_skill_filter,
                    save_goal=_save_cli_goal, mcp_task=mcp_task,
                    sandbox_mode=sandbox_mode, pending_input=pending_input,
                    settings_reopen=settings_reopen, attachments=attachments,
                    usage_accumulators=usage_accumulators, retry_indicator=retry_indicator,
                    show_welcome=True, replay_history=session_open.resumed and replay_history, fresh=fresh,
                    settings_reload=quiet_settings_reload and session_open.resumed,
                )

            # 9. Setup prompt_toolkit session
            from box_agent.cli_commands import CommandController, SessionSwitch
            from box_agent.cli_input import LegacyCommandInput, TerminalCompleter, prepare_input
            from box_agent.terminal_commands import COMMANDS, split_command

            command_completer = TerminalCompleter(workspace_dir, COMMANDS)

            # Custom style for prompt
            prompt_style = Style.from_dict(
                {
                    "prompt": "#00ff00 bold",  # Green and bold
                    "separator": "#666666",  # Gray
                }
            )

            # Custom key bindings
            kb = KeyBindings()

            @kb.add("c-u")  # Ctrl+U: Clear current line
            def _(event):
                """Clear the current input line"""
                event.current_buffer.reset()

            @kb.add("c-l")  # Ctrl+L: Clear screen (optional bonus)
            def _(event):
                """Clear the screen"""
                event.app.renderer.clear()

            @kb.add("c-j")  # Ctrl+J (对应 Ctrl+Enter)
            def _(event):
                """Insert a newline"""
                event.current_buffer.insert_text("\n")

            # Use FileHistory for persistent history across sessions (stored in user's home directory)
            history_file = state_path('.history')
            history_file.parent.mkdir(parents=True, exist_ok=True)
            session = PromptSession(
                history=FileHistory(str(history_file)),
                completer=command_completer,
                style=prompt_style,
                key_bindings=kb,
            )
            command_controller = CommandController(
                session=agent_session, workspace=workspace_dir,
                settings=terminal_settings,
                terminal=LegacyCommandInput(session), renderer=agent_session.agent._cli_renderer,
                config_path=config_path, session_id=logical_session_id, pending_input=pending_input,
            )
            command_completer.choices = command_controller.choices
            command_completer.menu.unavailable = await command_controller.command_filter(legacy=True)
            for path in attachments:
                await command_controller.dispatch(f"/attach {shlex.quote(path)}")
            if settings_reopen is not None:
                settings_reopen.commit()

            # 10. Interactive loop
            while True:
                try:
                    # Build prompt with optional sandbox session_id
                    if sandbox_mode:
                        # Try to get current session_id from sandbox tool
                        sandbox_session_id = None
                        for tool in tools:
                            if isinstance(tool, JupyterSandboxTool):
                                sandbox_session_id = tool.session_id
                                break
                        if sandbox_session_id:
                            prompt_parts = [
                                ("class:prompt", f"You [{sandbox_session_id}]"),
                                ("", " › "),
                            ]
                        else:
                            prompt_parts = [
                                ("class:prompt", "You"),
                                ("", " › "),
                            ]
                    else:
                        prompt_parts = [
                            ("class:prompt", "You"),
                            ("", " › "),
                        ]

                    # Get user input using prompt_toolkit
                    if command_controller.queued:
                        user_input = command_controller.queued.pop(0)
                    else:
                        user_input = await command_controller.terminal.read(prompt_parts)
                    if not user_input.strip():
                        continue
                    raw_user_input = user_input
                    command_invocation = None
                    explicit_skill_invocation = False

                    # Handle commands
                    if user_input.lstrip().startswith("/"):
                        head, tail = split_command(user_input)
                        command = head + (f" {tail}" if tail else "")
                        user_input = command
                        if (head not in {"/help", "/clear", "/clear_all", "/history", "/stats", "/sandbox",
                                         "/log", "/goal", "/memory", "/exit"}
                                or head == "/memory" and (tail == "instructions" or tail.startswith("instructions "))):
                            outcome = await command_controller.dispatch(raw_user_input)
                            if outcome.resume:
                                raise SessionSwitch(outcome.resume, outcome.config_file, outcome.workspace,
                                                    previous_session=agent_session,
                                                    settings_reopen=outcome.settings_reopen,
                                                    replay_history=outcome.replay_history,
                                                    reload_tools=outcome.reload_tools)
                            if outcome.exit:
                                break
                            if outcome.prompt is not None:
                                user_input, command = outcome.prompt, ""
                                command_invocation = outcome.command_invocation
                                explicit_skill_invocation = outcome.explicit_skill_invocation
                            elif outcome.handled:
                                continue

                        if command in ["/exit", "/quit", "/q"]:
                            print(f"\n{Colors.BRIGHT_YELLOW}👋 Goodbye! Thanks for using Box Agent{Colors.RESET}\n")
                            print_stats(agent, session_start)
                            break

                        elif command == "/help":
                            print_help()
                            continue

                        elif command == "/clear":
                            raise command_controller.new_conversation(raw_user_input)

                        elif command == "/clear_all":
                            # Clear both message history AND sandbox kernel
                            cleared_count = await _clear_cli_history(agent_session)
                            if sandbox_mode:
                                await JupyterSandboxTool.shutdown_all()
                                print(f"{Colors.GREEN}✅ Cleared {cleared_count} messages and shut down sandbox kernel{Colors.RESET}\n")
                            else:
                                print(f"{Colors.GREEN}✅ Cleared {cleared_count} messages{Colors.RESET}\n")
                            continue

                        elif command == "/history":
                            print(f"\n{Colors.BRIGHT_CYAN}Current session message count: {len(agent.messages)}{Colors.RESET}\n")
                            continue

                        elif command == "/stats":
                            print_stats(agent, session_start)
                            continue

                        elif command == "/sandbox":
                            if sandbox_mode:
                                # Find the sandbox status tool and execute it
                                for tool in tools:
                                    if isinstance(tool, SandboxStatusTool):
                                        result, _ = await invoke_tool_with_permissions(tool, {})
                                        if result.success:
                                            print(f"\n{Colors.BRIGHT_CYAN}{result.content}{Colors.RESET}\n")
                                        else:
                                            print(f"{Colors.RED}❌ {result.error}{Colors.RESET}\n")
                                        break
                            else:
                                print(f"{Colors.YELLOW}⚠️  Sandbox mode not enabled{Colors.RESET}\n")
                            continue

                        elif command == "/log" or command.startswith("/log "):
                            # Parse /log command
                            parts = user_input.split(maxsplit=1)
                            if len(parts) == 1:
                                # /log - show log directory
                                show_log_directory(open_file_manager=True)
                            else:
                                # /log <filename> - read specific log file
                                filename = parts[1].strip("\"'")
                                read_log_file(filename)
                            continue

                        elif command == "/goal" or command.startswith("/goal "):
                            handle_goal_command(agent, user_input)
                            _save_cli_goal()
                            continue

                        elif command == "/memory" or command.startswith("/memory "):
                            parts = user_input.split(maxsplit=1)
                            sub = parts[1].strip().lower() if len(parts) > 1 else ""
                            if sub == "review":
                                if not uses_local_memory(memory_mgr):
                                    print(f"{Colors.YELLOW}⚠️  当前后端未启用本地记忆晋升。{Colors.RESET}\n")
                                else:
                                    from box_agent.cli_memory_proposal import CLIMemoryProposalNegotiator
                                    from box_agent.events import MemoryProposalEvent, MemoryPromotionCandidate
                                    entries = await asyncio.to_thread(
                                        memory_mgr.list_promotion_candidates,
                                        hit_threshold=agent_session.config.agent.memory_promotion_hit_threshold,
                                        cooldown_days=0,  # manual review bypasses cooldown
                                    )
                                    if not entries:
                                        print(f"{Colors.DIM}🧠 暂无可升级到核心记忆的候选条目。{Colors.RESET}\n")
                                    else:
                                        await asyncio.to_thread(
                                            memory_mgr.mark_proposed,
                                            [e.id for e in entries],
                                        )
                                        evt = MemoryProposalEvent(
                                            candidates=tuple(
                                                MemoryPromotionCandidate(
                                                    entry_id=e.id,
                                                    content=e.content,
                                                    hits=e.hits,
                                                    confidence=e.confidence,
                                                ) for e in entries
                                            )
                                        )
                                        await CLIMemoryProposalNegotiator(memory_mgr).negotiate(evt)
                            else:
                                print(f"{Colors.DIM}用法: /memory review — 审阅可升级到核心记忆的候选条目{Colors.RESET}\n")
                            continue

                        elif command and resolve_explicit_skill_invocation(agent_session.skill_loader, user_input) is None:
                            print(f"{Colors.RED}❌ Unknown command: {user_input}{Colors.RESET}")
                            print(f"{Colors.DIM}Type /help to see available commands{Colors.RESET}\n")
                            continue

                    # Normal conversation - exit check
                    if user_input.lower() in ["exit", "quit", "q"]:
                        print(f"\n{Colors.BRIGHT_YELLOW}👋 Goodbye! Thanks for using Box Agent{Colors.RESET}\n")
                        print_stats(agent, session_start)
                        break

                    # Run Agent with Esc cancellation support
                    # Finish background MCP discovery. Deferred mode leaves ordinary
                    # MCP tools catalog-only; legacy eager mode registers them here.
                    await _complete_cli_mcp_loading(agent_session, mcp_task)
                    mcp_task = None  # clear so we don't re-await the cached result each turn

                    print(
                        f"\n{Colors.BRIGHT_BLUE}Agent{Colors.RESET} {Colors.DIM}›{Colors.RESET} "
                        f"{Colors.DIM}Thinking... (Esc to cancel){Colors.RESET}\n"
                    )
                    selection_text = ("\n".join(block["text"] for block in command_invocation["expandedInput"]["blocks"]
                                               if block["type"] == "text") if command_invocation else user_input)
                    await _select_cli_skills(selection_text)
                    _apply_skill_filter(selection_text)
                    agent_session.source_text = bind_user_source_text(
                        agent.tools, agent_session.source_text, user_input
                    )
                    prepared_input = prepare_input(user_input, workspace_dir, command_controller.attachments,
                        extra_allowed_directories=agent_session.agent._input_allowed_directories)
                    command_controller.last_prompt = user_input
                    command_controller.last_attachments = tuple(command_controller.attachments)
                    command_controller.attachments.clear()

                    # Reset the shared session cancellation flag for this user turn.
                    agent_session.cancelled = False

                    esc_listener_stop = threading.Event()
                    esc_cancelled = [False]

                    def esc_key_listener():
                        """Listen for Esc key in a separate thread."""
                        if platform.system() == "Windows":
                            try:
                                import msvcrt

                                while not esc_listener_stop.is_set():
                                    if msvcrt.kbhit():
                                        char = msvcrt.getch()
                                        if char == b"\x1b":  # Esc
                                            print(f"\n{Colors.BRIGHT_YELLOW}⏹️  Esc pressed, cancelling...{Colors.RESET}")
                                            esc_cancelled[0] = True
                                            break
                                    esc_listener_stop.wait(0.05)
                            except Exception:
                                pass
                            return

                        # Linux
                        try:
                            import select
                            import termios
                            import tty

                            fd = sys.stdin.fileno()
                            old_settings = termios.tcgetattr(fd)

                            try:
                                tty.setcbreak(fd)
                                while not esc_listener_stop.is_set():
                                    rlist, _, _ = select.select([sys.stdin], [], [], 0.05)
                                    if rlist:
                                        char = sys.stdin.read(1)
                                        if char == "\x1b":  # Esc
                                            print(f"\n{Colors.BRIGHT_YELLOW}⏹️  Esc pressed, cancelling...{Colors.RESET}")
                                            esc_cancelled[0] = True
                                            break
                            finally:
                                termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
                        except Exception:
                            pass

                    esc_thread = threading.Thread(target=esc_key_listener, daemon=True)
                    esc_thread.start()

                    try:
                        with _cli_traced_turn(
                            trace_writer, content=user_input,
                            desktop=agent_session.config.agent.memory_backend_type == "desktop",
                        ) as traced_turn:
                            agent_task = asyncio.create_task(
                                _run_session_turn(
                                    agent_session,
                                    user_message=prepared_input,
                                    command_invocation=command_invocation,
                                    explicit_skill_invocation=explicit_skill_invocation,
                                    session_id=logical_session_id,
                                    turn_id=traced_turn.turn_id,
                                    force_plan_start=agent_session.force_plan_start,
                                    current_turn_text=user_input,
                                )
                            )
                            try:
                                agent_session.force_plan_start = False

                                while not agent_task.done():
                                    if esc_cancelled[0] and agent_session.run_handle.is_active:
                                        await agent_session.run_handle.cancel()
                                    await asyncio.sleep(0.1)

                                traced_turn.content = agent_task.result()
                                traced_turn.stop_reason = agent.last_stop_reason
                            finally:
                                # The child inherits this trace context: settle it before
                                # closing the turn or returning to the next CLI prompt.
                                if not agent_task.done():
                                    agent_task.cancel()
                                    await asyncio.gather(agent_task, return_exceptions=True)

                    except asyncio.CancelledError:
                        print(f"\n{Colors.BRIGHT_YELLOW}⚠️  Agent execution cancelled{Colors.RESET}")
                    finally:
                        agent_session.cancelled = False
                        esc_listener_stop.set()
                        esc_thread.join(timeout=0.2)
                        _save_cli_goal()
                        if agent_session.skill_scratch_dir is not None:
                            try:
                                await acleanup_skill_scratch_dir(agent_session.skill_scratch_dir)
                            except Exception as cleanup_error:
                                print(
                                    f"{Colors.YELLOW}⚠️  Failed to clean Skill scratch: "
                                    f"{cleanup_error}{Colors.RESET}",
                                    file=sys.stderr,
                                )

                    # Visual separation
                    print(f"\n{Colors.DIM}{'─' * 60}{Colors.RESET}\n")

                except EOFError:
                    print(
                        f"\n{Colors.BRIGHT_YELLOW}👋 Goodbye! Thanks for using Box Agent"
                        f"{Colors.RESET}\n"
                    )
                    print_stats(agent, session_start)
                    break

                except KeyboardInterrupt:
                    print(f"\n\n{Colors.BRIGHT_YELLOW}👋 Interrupt signal detected, exiting...{Colors.RESET}\n")
                    print_stats(agent, session_start)
                    break

                except SessionSwitch as switch:
                    switch.pending_input = command_controller.take_pending_input()
                    if switch.settings_reopen is not None:
                        switch.settings_reopen.pending_input = switch.pending_input
                    raise

                except Exception as e:
                    print(f"\n{Colors.RED}❌ Error: {e}{Colors.RESET}")
                    print(f"{Colors.DIM}{'─' * 60}{Colors.RESET}\n")

            return 0
        finally:
            from box_agent.session_assembly import attach_cleanup_error

            primary_error = sys.exc_info()[1]
            try:
                await agent_session.aclose()
            except BaseException as cleanup_error:
                if primary_error is None:
                    raise
                attach_cleanup_error(primary_error, cleanup_error)
            finally:
                try:
                    await cleanup_mcp_connections()
                except Exception:
                    pass
    finally:
        from box_agent.session_assembly import close_owned_clients
        try:
            if terminal_runtime is not None:
                await terminal_runtime.aclose()
        finally:
            try:
                await close_owned_clients(owned_clients)
            finally:
                try:
                    if session_log is not None:
                        session_log.close()
                finally:
                    memory_log_scope.close()


WELCOME_BADGE = ("▛▀▀▀▜", "▌:/ ▐", "▙▄▄▄▟")


def _render_welcome_line(theme, columns: int, parts: tuple[tuple[str, str, dict[str, bool]], ...]) -> str:
    """按终端宽度截断整行后给各段套色；截断只发生在行尾。"""

    plain = "".join(text for text, _token, _style in parts)
    shown = truncate_with_ellipsis(plain, columns)
    rendered: list[str] = []
    consumed = 0
    for text, token, style in parts:
        if consumed >= len(shown):
            break
        piece = shown[consumed:consumed + len(text)]
        consumed += len(piece)
        rendered.append(theme.ansi(piece, token, **style))
    if consumed < len(shown):
        _text, token, style = parts[-1]
        rendered.append(theme.ansi(shown[consumed:], token, **style))
    return "".join(rendered)


def format_welcome_area(workspace: str | Path, *, model: str, provider: str,
                        theme, effort: str = "default", width: int | None = None) -> str:
    """按 ui.md §4.2 格式化无边框三行欢迎区；超出终端宽度的行按显示宽度以 `…` 截断。"""
    from box_agent.cli_effort import effort_label_fragments

    columns = width if width is not None else shutil.get_terminal_size(fallback=(80, 24)).columns
    effort_parts = tuple(
        (text, style.removeprefix("class:") if style.startswith("class:effort-") else "inactive", {})
        for style, text in effort_label_fragments(effort)
    )
    rows = (
        (("Box Agent", "text", {"bold": True}), (f" v{__version__}", "inactive", {})),
        ((f"{model} ", "inactive", {}), *effort_parts, (f" · {provider}", "inactive", {})),
        ((str(workspace), "inactive", {}),),
    )
    lines = []
    for badge, segments in zip(WELCOME_BADGE, rows):
        parts = ((f" {badge}   ", "claude", {}), *segments)
        lines.append(_render_welcome_line(theme, columns, parts))
    return "\n".join(lines)


async def _print_terminal_header(session, settings, workspace: Path, session_id: str, *,
                                 width: int | None = None) -> Callable[..., Awaitable[None]] | None:
    from box_agent.cli_screen import ScreenTranscript
    from box_agent.terminal_welcome import WelcomeInfo, welcome_info

    renderer = getattr(session.agent, "_cli_renderer", None)
    theme = getattr(renderer, "theme", None)
    if theme is None:
        from box_agent import cli_theme
        theme = cli_theme.resolve_theme(settings.theme, stream=sys.stdout)
    info = await welcome_info(session)

    def snapshot():
        return info.labels(session), getattr(renderer, "theme", None) or theme

    def render_for(labels, current_theme):
        model, effort, provider = labels

        def render(columns: int | None) -> str:
            return format_welcome_area(workspace, model=model, effort=effort, provider=provider,
                                       theme=current_theme, width=columns)

        return render

    state = snapshot()
    stream = sys.stdout
    if isinstance(stream, ScreenTranscript):
        # Windows 下视口可能比终端少一列；按当前视口截断，缩放后也不把省略号折到下一行。
        seq = stream.add_user_message(render_for(*state), gap_after=True)

        def redraw():
            nonlocal state
            updated = snapshot()
            if updated != state:
                state = updated
                stream.update_render(seq, render_for(*state))

        async def refresh(*, reset: bool = False):
            nonlocal info, seq
            if not info.is_current(session):
                # 先移除上一个身份的套餐与名称，查询新身份期间也不串号。
                info = WelcomeInfo()
                redraw()
                info = await welcome_info(session)
            redraw()
            if reset:
                seq = stream.add_user_message(render_for(*state), gap_after=True)

        return refresh
    header = render_for(*state)(width)
    if renderer is not None and renderer.modern_interactive:
        renderer.render_startup_line(header, gap_after=True)
    else:
        print(header)
    return None


def _print_terminal_exit(renderer, session_id: str) -> None:
    theme = getattr(renderer, "theme", None)
    text = f"Resume this session with: box-agent --resume {session_id}"
    print(theme.ansi(text, "inactive") if theme is not None else text)


def _extract_message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
        ]
        return "\n".join(part for part in parts if part)
    return ""


def _replay_resumed_session(agent, renderer) -> None:
    """按 ui.md §4.2、§4.4 重放恢复会话的历史消息。"""

    if renderer is None:
        return
    log = getattr(agent, "session_log", None)
    records = renderer.restore_turn_metrics(log)
    if records and log.has_event_type("compaction/start"):
        # 模型只看到压缩后的上下文；恢复历史时按原消息序号显示完成行，不把摘要副本算作新轮次。
        history = ((seq, message) for seq, message, _ in log.history_messages())
    else:
        history = ((getattr(message, "_surface_seq", None), message) for message in getattr(agent, "messages", ()))
    for seq, message in history:
        role = getattr(message.role, "value", str(message.role))
        if role == "system":
            continue
        if getattr(message, "runtime_kind", None) is not None or getattr(message, "source", "user") == "runtime":
            continue
        text = _extract_message_text(getattr(message, "content", ""))
        if not text:
            continue
        if role == "user":
            renderer.render_user_echo(text, replayed=True)
        elif role == "assistant":
            renderer.render(ContentEvent(content=text), replayed=True)
            renderer.render(DoneEvent(StopReason.END_TURN, ""), replayed=True,
                            replay_record=records.get(seq))


def _read_compaction_summary(session, compaction) -> str | None:
    """读取压缩摘要全文：优先读取有效文件路径，否则从会话压缩锚点消息取 summary_body。"""

    if compaction.mode == "resource_shedding":
        # 仅卸载正文的压缩没有摘要，锚点消息里的旧摘要不属于本次事件（ui.md §5.4）。
        return None
    summary_path = getattr(compaction, "summary_path", None)
    if summary_path and summary_path not in {"shared", "independent", "deterministic"}:
        candidate = Path(summary_path)
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8")
    agent = getattr(session, "agent", None)
    messages = getattr(agent, "messages", ()) if agent is not None else ()
    for message in reversed(messages):
        if getattr(message, "compaction_node", None) in {"summary_head", "fallback_head"}:
            body = getattr(message, "summary_body", None)
            if isinstance(body, str) and body.strip():
                return body
            content = getattr(message, "content", None)
            if isinstance(content, str) and content.strip():
                return content
    return None


def _accumulate_usage(accumulator, usage: dict[str, Any], *, main: bool = True) -> None:
    """把一次响应报告的 usage 交给会话累计器（ui.md §5.5）。

    main=False 是子代理的模型调用：只计入会话累计，不改“最近一次响应”。
    """

    reported = TokenUsage(
        prompt_tokens=usage["prompt_tokens"],
        completion_tokens=usage["completion_tokens"],
        total_tokens=usage["total_tokens"],
        cache_read_input_tokens=usage.get("cached_tokens", 0),
        cache_read_input_tokens_reported="cached_tokens" in usage,
    )
    if main:
        accumulator.add(reported)
    else:
        accumulator.add_total(reported)


def _session_usage_accumulator(
    accumulators: dict[str, UsageAccumulator] | None,
    session_id: str,
    fallback: UsageAccumulator,
) -> UsageAccumulator:
    """按会话 ID 保留累计器：同一会话重开沿用旧累计，切到别的会话重新计数。"""

    if accumulators is None:
        return fallback
    return accumulators.setdefault(session_id, fallback)


def _apply_startup_effort(session, effort: str) -> bool:
    """启动时应用设置里的 effort；当前模型不支持该档位时提示一行并回落。"""

    from box_agent.terminal_models import effort_id, effort_options, set_effort

    if effort != "default":
        choices = {choice["id"]: choice for choice in effort_options(session)}
        effort = effort_id(choices, effort)
        if effort not in choices:
            print(f"Effort {effort!r} is unavailable for the current model; using provider default.")
            return False
    set_effort(session, effort)
    return True


# 后台运行的记录视图任务：保存引用，避免运行中的任务被垃圾回收。
_transcript_view_tasks: set[asyncio.Task] = set()


def _open_transcript_view(renderer, terminal) -> None:
    """Ctrl+O 接线：在后台任务里用 in_terminal 运行完整记录视图（ui.md §4.10）。"""

    task = asyncio.get_running_loop().create_task(
        cli_transcript.show_transcript(
            renderer,
            input=terminal.session.input,
            output=terminal.session.output,
        )
    )
    _transcript_view_tasks.add(task)
    task.add_done_callback(_transcript_view_tasks.discard)


async def _run_shell_mode_command(session, terminal, renderer, command: str) -> None:
    """按 ui.md §3.1 在工作区直接执行 shell 模式命令并渲染回显与折叠输出。"""

    from box_agent import terminal_shell

    cleaned = command.strip()
    if not cleaned:
        return
    if session.turn_active or session.run_handle.is_active:
        renderer._render_error_lines(
            "A turn is running; wait for it to finish before running a shell command."
        )
        return
    renderer.render_shell_command(cleaned)
    renderer.activity = "running"
    shell_task = asyncio.create_task(
        terminal_shell.run_shell_command(session, cleaned, timeout=120.0)
    )
    interrupt_task = asyncio.create_task(terminal.wait_for_interrupt())
    try:
        done, _ = await asyncio.wait(
            {shell_task, interrupt_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if interrupt_task in done and shell_task not in done:
            interrupted = False
            try:
                interrupted = bool(interrupt_task.result())
            except BaseException:
                interrupted = True
            if interrupted:
                shell_task.cancel()
                await asyncio.gather(shell_task, return_exceptions=True)
                renderer.render_shell_interrupted()
                return
            result = await shell_task
            renderer.render_shell_result(result)
            return
        if not interrupt_task.done():
            interrupt_task.cancel()
        await asyncio.gather(interrupt_task, return_exceptions=True)
        result = await shell_task
        renderer.render_shell_result(result)
    except asyncio.CancelledError:
        if not shell_task.done():
            shell_task.cancel()
            await asyncio.gather(shell_task, return_exceptions=True)
        if not interrupt_task.done():
            interrupt_task.cancel()
            await asyncio.gather(interrupt_task, return_exceptions=True)
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        renderer._render_error_lines(str(exc))
    finally:
        if not interrupt_task.done():
            interrupt_task.cancel()
            await asyncio.gather(interrupt_task, return_exceptions=True)
        renderer.activity = "ready"


def _create_status_line(session, *, workspace_dir: Path, session_id: str,
                        controller, terminal, renderer):
    """按 ui.md §5.6 建立状态行执行器；未配置状态行时返回 None。"""

    from box_agent.cli_statusline import (
        StatusLineRunner,
        build_status_line_payload,
        install_permission_mode_trigger,
        load_status_line_config,
    )

    try:
        config = load_status_line_config(workspace_dir)
    except ValueError as exc:
        renderer._render_error_lines(str(exc))
        return None
    if config is None:
        return None
    runner = StatusLineRunner(
        config,
        workspace=workspace_dir,
        payload=lambda: build_status_line_payload(
            session_id=session_id,
            workspace=workspace_dir,
            model=session.config.llm.model,
            effort=controller.settings.effort,
            context=controller.context_info(),
            added_dirs=getattr(session.agent, "_input_allowed_directories", ()),
        ),
        on_update=lambda: terminal.session.app.invalidate(),
        size=lambda: (terminal.columns(), terminal.session.output.get_size().rows),
    )
    terminal.configure_host(status_line=lambda: runner.lines,
                            status_line_padding=runner.padding)
    renderer.status_refresh = runner.trigger
    install_permission_mode_trigger(controller, runner)
    return runner


@asynccontextmanager
async def _terminal_scope(renderer, status_line, display):
    """交互终端主循环的作用域：任何退出路径都回收状态行命令。"""

    try:
        with display.running():
            yield
    finally:
        if status_line is not None:
            renderer.status_refresh = None
            await status_line.close()


class _ImageInput(str):
    """带图片的输入文本：排队、命令判断与重试沿用 str 处理，轮到该轮时补回图片块。"""

    images: tuple[dict[str, Any], ...]

    def __new__(cls, text: str, images: Iterable[dict[str, Any]]) -> "_ImageInput":
        value = super().__new__(cls, text)
        value.images = tuple(images)
        return value

    def __getnewargs__(self) -> tuple[str, tuple[dict[str, Any], ...]]:
        # 深拷贝与 pickle 按 str 子类的构造参数重建；不带参数会丢失图片块。
        return str(self), self.images


def _submitted_text(value: str | UserInput | None) -> str | None:
    """提交内容转成文本；UserInput 的非文本块记在文本上，随该轮发给模型。"""

    if isinstance(value, UserInput):
        return _ImageInput(value.user_text, (block for block in value.blocks if block["type"] != "text"))
    return value


def _input_images(text: str) -> tuple[dict[str, Any], ...]:
    """输入文本随附的图片块。"""

    return text.images if isinstance(text, _ImageInput) else ()


_IMAGE_PLACEHOLDER = re.compile(r"\[Image #\d+\]")


def _builtin_command_image_placeholders(text: str) -> tuple[str, ...] | None:
    """内置命令只带图片占位时的占位序列（按原顺序）；其余输入返回 None。

    ``/model [Image #1]`` 里的占位不是命令参数：命令按不带参数执行，
    命令没有用到图片时再把占位与图片放回输入草稿。
    """

    from box_agent.terminal_commands import COMMANDS, split_command

    command, arguments = split_command(text)
    if command not in COMMANDS or command == "/steer" or not _input_images(text):
        return None
    placeholders = tuple(_IMAGE_PLACEHOLDER.findall(arguments))
    if not placeholders or _IMAGE_PLACEHOLDER.sub("", arguments).strip():
        return None
    return placeholders


def _first_prompt(agent) -> str | None:
    """会话已有的首条用户提示；运行时注入的消息不计。"""

    for message in getattr(agent, "messages", ()):
        role = getattr(message.role, "value", str(message.role))
        if role == "user" and getattr(message, "source", None) != "runtime":
            text = _extract_message_text(message.content)
            if text:
                return text
    return None


def _same_workspace(left: Path, right: Path) -> bool:
    """比较两个工作区是否同一目录；Windows 上按不区分大小写的规范路径比较。"""

    return (os.path.normcase(str(Path(left).resolve()))
            == os.path.normcase(str(Path(right).resolve())))


def _trust_dialog_available() -> bool:
    """信任对话只在交互终端出现：stdin 是 TTY 且终端面板可用（ui.md §5.7）。

    管道输入、stdout 不是 TTY 或 TERM=dumb 时不弹对话，行为与接线前一致。
    """

    return sys.stdin.isatty() and cli_panels.interactive_panels()


async def _confirm_trust(terminal, workspace: Path) -> bool:
    """显示首次信任对话；接受后记录信任，拒绝返回 False（ui.md §5.7、data-model.md §3.6）。"""

    if not await cli_trust.trust_dialog(terminal, workspace):
        return False
    await run_session_io(cli_trust.record_trust, box_agent_home(), workspace)
    return True


async def _resolve_command_invocation(workspace: Path, session, value: UserInput) -> dict[str, Any]:
    """按同一份输入重新解析命令调用，图片随展开后的输入发给模型（ui.md §5.7）。"""

    from box_agent.custom_commands import aload_command_catalog

    loader = session.skill_loader
    catalog = await aload_command_catalog(
        workspace, skill_names=loader.list_skills() if loader is not None else ())
    invocation = catalog.resolve(value)
    if invocation is None:
        raise ValueError("Command invocation does not match the submitted input")
    return invocation.snapshot()


@asynccontextmanager
async def _terminal_title(write: Callable[[str], None] | None):
    """终端标题的作用域：退出时清空，含异常退出路径（ui.md §5.7）。"""

    try:
        yield
    finally:
        if write is not None:
            write(cli_notify.title_sequence(""))


class _RetryIndicator:
    """模型请求重试期间的指示行（ui.md §4.5）：排定后按秒倒数，到重试时刻自动失效。"""

    def __init__(self, *, clock: Callable[[], float] = monotonic) -> None:
        self._clock = clock
        self._pending: tuple[str, int, int, float, float] | None = None
        self._timer: asyncio.TimerHandle | None = None
        self.invalidate: Callable[[], None] | None = None

    def clear(self) -> None:
        """取消等待后不把上一轮的倒计时留到下一轮。"""

        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._pending = None

    def schedule(self, exception: Exception, attempt: int, maximum: int, delay: float) -> None:
        """记录一次已排定的重试，并每秒刷新一次指示行直到重试时刻。"""

        from box_agent.payload_privacy import redact_diagnostic_text

        self.clear()
        started_at = self._clock()
        reason = redact_diagnostic_text(str(exception)) or type(exception).__name__
        self._pending = (reason, attempt, maximum, started_at, delay)
        loop = asyncio.get_running_loop()

        def tick() -> None:
            remaining = delay - (self._clock() - started_at)
            if remaining > 0:
                self._timer = loop.call_later(remaining - math.ceil(remaining) + 1, tick)
            else:
                self.clear()
            self._refresh()

        tick()

    def fragments(self, width: int) -> list[tuple[str, str]]:
        """重试等待期间返回重试行片段，其余时间返回空列表。"""

        if self._pending is None:
            return []
        reason, attempt, maximum, started_at, delay = self._pending
        remaining = delay - (self._clock() - started_at)
        if remaining <= 0:
            self.clear()
            return []
        tail = f"retrying in {math.ceil(remaining)}s · attempt {attempt}/{maximum}"
        cause = truncate_with_ellipsis(" ".join(reason.split()), width - 5 - calculate_display_width(tail))
        body = " · ".join(part for part in (cause, tail) if part)
        return [("class:claude", "✻"), ("", " "), ("class:text", body)]

    def _refresh(self) -> None:
        if self.invalidate is not None:
            self.invalidate()


def _request_failed(result) -> bool:
    """只提示重发已终止的模型请求；工具错误、可恢复警告和手动中断不置位。"""
    error = result.error or {}
    details = error.get("error_details") or {}
    return result.stop_reason == "error" and (
        details.get("source") == "llm_provider"
        or error.get("error_code") == "LLM_PROVIDER_STALE_TIMEOUT"
    )


async def _run_interactive_terminal(
    session, *, workspace_dir: Path, config_path: Path, settings, session_id: str,
    trace_writer, session_start, select_skills, filter_skills, save_goal,
    mcp_task, sandbox_mode: bool, pending_input: "PendingTerminalState | None" = None,
    settings_reopen=None, attachments: tuple[str, ...] = (),
    usage_accumulators: dict[str, UsageAccumulator] | None = None,
    retry_indicator: "_RetryIndicator | None" = None,
    show_welcome: bool = False, replay_history: bool = False, fresh: "FreshConversation | None" = None,
    settings_reload: bool = False,
) -> int:
    from box_agent.cli_screen import TerminalDisplay, suspend_screen
    from box_agent.cli_commands import COMMANDS, CommandController, SessionSwitch
    from box_agent.terminal_balance import OfficeBalance
    from box_agent.terminal_commands import split_command
    from box_agent import cli_clipboard
    from box_agent.cli_input import (
        PausingNegotiator,
        TerminalInput,
        TerminalPermissionNegotiator,
        apply_plan_approval_choice,
        prepare_input,
    )

    agent = session.agent
    renderer = agent._cli_renderer

    def _indicator_fragments() -> list[tuple[str, str]]:
        """重试等待期间显示重试行，其余时间显示运行中指示器（ui.md §4.5）。"""

        if retry_indicator is not None:
            fragments = retry_indicator.fragments(terminal.columns())
            if fragments:
                return fragments
        return renderer.live_fragments()

    display = TerminalDisplay(settings.tui)
    terminal = TerminalInput(workspace=workspace_dir, history_path=state_path(".history"),
                             commands=COMMANDS, theme=settings.theme, display=display,
                             toggle_details=lambda: _open_transcript_view(renderer, terminal),
                             todo_panel_formatter=renderer.format_todo_panel,
                             indicator=_indicator_fragments)
    if retry_indicator is not None:
        retry_indicator.invalidate = lambda: terminal.session.app.invalidate()

    async def _confirm_workspace_trust(destination: Path) -> bool:
        """切换工作区前确认目标目录的信任；非交互环境不询问（ui.md §5.7）。

        拒绝返回 False，调用方保持原工作区；已信任或非交互环境直接放行。
        """

        if not _trust_dialog_available():
            return True
        if await run_session_io(cli_trust.is_trusted, box_agent_home(), destination):
            return True
        return await _confirm_trust(terminal, destination)

    startup_notices: list[str] = []
    controller = CommandController(session=session, workspace=workspace_dir, settings=settings,
                                   terminal=terminal, renderer=renderer, config_path=config_path,
                                   session_id=session_id, pending_input=pending_input,
                                   notify_pending=startup_notices.append,
                                   confirm_workspace_trust=_confirm_workspace_trust)
    terminal.set_editor_mode(settings.editor_mode)
    notifier = cli_notify.Notifier(lambda: controller.settings.notification_channel,
                                   terminal.write_sequence)
    terminal.on_activity = notifier.note_keypress
    terminal.on_permission_dialog = notifier.permission_requested
    first_prompt = _first_prompt(agent)
    write_title = terminal.write_sequence if sys.stdin.isatty() and cli_panels.interactive_panels() else None

    def _refresh_title(*, show: bool = True) -> str:
        """终端标题：会话名称优先，未命名时取首条提示首行（ui.md §5.7）。"""

        name = controller.sessions.metadata(controller.log).get("title")
        text = cli_notify.title_text(name, first_prompt)
        if show and write_title is not None:
            write_title(cli_notify.title_sequence(text))
        return text

    async def _during_run(value) -> None:
        """运行中提交的输入：带图片的 /steer 注入图片，其余交给控制器排队。"""

        text = _submitted_text(value)
        command, tail = split_command(text)
        # 只回显本轮立即执行的指令；排队的指令由空闲循环出队时回显一次。
        if (command in {"/queue", "/add-dir"} or (command == "/stop" and not tail)
                or (command == "/steer" and tail)):
            renderer.render_command_echo(text)
        images = _input_images(text)
        if images and command == "/steer" and tail:
            from box_agent.api import ControlCommand
            await session.run_handle.send(ControlCommand.inject_message(
                prepare_input(tail, workspace_dir, images=images,
                              extra_allowed_directories=agent._input_allowed_directories)))
            return
        await controller.during_run(text)

    # 恢复会话后任务项已进 store：同步一次快照，/todos 与 Ctrl+T 才能列出任务项。
    await controller.sync_todos()
    # 累计器按会话 ID 保留：同一会话重开沿用旧累计，切到别的会话重新计数。
    controller.usage = _session_usage_accumulator(
        usage_accumulators, session_id, controller.usage)
    if not (show_welcome and replay_history):
        renderer.restore_turn_metrics(getattr(agent, "session_log", None))
    renderer.usage_reported = lambda usage, *, main=True: _accumulate_usage(
        controller.usage, usage, main=main)
    status_line = _create_status_line(
        session, workspace_dir=workspace_dir, session_id=session_id,
        controller=controller, terminal=terminal, renderer=renderer)
    if status_line is not None:
        status_line.trigger()
    async def _set_permission_mode(mode: str) -> None:
        try:
            await controller.apply_setting("permission_mode", mode)
        except Exception as exc:
            renderer._render_error_lines(str(exc))
            raise
        terminal.session.app.invalidate()

    async def _cycle_permission_mode() -> str:
        try:
            mode = await controller.cycle_permission_mode()
        except Exception as exc:
            renderer._render_error_lines(str(exc))
            raise
        terminal.session.app.invalidate()
        return mode

    balance = OfficeBalance(
        session, lambda: terminal.session.app.invalidate(), session_id=session_id,
        animate_consumed=not renderer.prefers_reduced_motion,
    )
    terminal.configure_host(
        unavailable_commands=await controller.command_filter(),
        permission_mode=lambda: controller.settings.permission_mode,
        set_permission_mode=_set_permission_mode,
        cycle_permission_mode=_cycle_permission_mode,
        context_info=controller.context_info,
        office_points=lambda: balance.label,
        session_metrics=lambda: (balance.consumed_label, getattr(renderer, "session_cache_percent", None)),
        queued_messages=lambda: tuple(controller.queued),
        pop_queued_message=controller.pop_queued_message,
        tasks_provider=controller.todo_snapshot,
        todo_panel_formatter=renderer.format_todo_panel,
        request_background=lambda: session.run_handle.request_background(),
        on_shell_command=lambda command: _run_shell_mode_command(
            session, terminal, renderer, command
        ),
    )
    terminal._status = controller.footer
    terminal.session.completer.choices = controller.choices
    if agent._permission_negotiator is not None:
        agent.set_permission_negotiator(
            TerminalPermissionNegotiator(
                terminal,
                session.grant_store,
                session.run_handle.cancel,
                permission_mode=lambda: controller.settings.permission_mode,
                set_permission_mode=_set_permission_mode,
            )
        )
    if agent._proposal_negotiator is not None:
        agent.set_memory_proposal_negotiator(PausingNegotiator(terminal, agent._proposal_negotiator))

    idle_input_task = None
    async with _terminal_scope(renderer, status_line, display), _terminal_title(write_title), balance:
        if fresh is not None:
            if fresh.account is not None:
                balance.restore_account(fresh.account)
            if renderer.modern_interactive:
                display.clear_scrollback(terminal.session.output)
        refresh_welcome = None
        if show_welcome:
            refresh_welcome = await _print_terminal_header(session, settings, workspace_dir, session_id)
            if replay_history:
                _replay_resumed_session(agent, renderer)
            elif settings_reload and display.mode == "fullscreen":
                # 新的备用屏重画已提交的对话，不给进程内的详情记录重复记账。
                # 经典模式的原终端滚动历史未被清掉，不需要重放。
                details, renderer.transcript = renderer.transcript, None
                try:
                    _replay_resumed_session(agent, renderer)
                finally:
                    renderer.transcript = details
        if fresh is not None:
            renderer.render_command_echo(fresh.command)
        idle_title = _refresh_title()
        for path in attachments:
            try:
                await controller.dispatch(f"/attach {shlex.quote(path)}")
            except (ValueError, KeyError, OSError, RuntimeError) as exc:
                print(f"Error: {exc}")
        if settings_reopen is not None:
            settings_reopen.commit()
        for notice in startup_notices:
            renderer.render_startup_line(notice)
        while True:
            # 模型请求也可能轮换令牌；只在回到输入时核对，不在重绘时联网。
            if refresh_welcome:
                await refresh_welcome()
            balance.sync()
            try:
                if controller.queued:
                    user_text = controller.queued.pop(0)
                elif idle_input_task is not None:
                    pending, idle_input_task = idle_input_task, None
                    user_text = _submitted_text(await pending)
                else:
                    user_text = _submitted_text(await terminal.read())
                if not user_text.strip():
                    continue
                command_invocation = None
                explicit_skill_invocation = False
                submitted_text = user_text
                if user_text.lower() in {"exit", "quit", "q"}:
                    break
                is_command = user_text.lstrip().startswith("/")
                if is_command:
                    images = _input_images(user_text)
                    command, arguments = split_command(user_text)
                    placeholders = _builtin_command_image_placeholders(user_text)
                    # /clear 成功清屏后再回显；其他命令在输出或打开面板前回显原文。
                    if command != "/clear" or (arguments and placeholders is None):
                        renderer.render_command_echo(command if placeholders is not None else submitted_text)
                    if user_text.lower() in {"/exit", "/quit", "/q"}:
                        break
                    if placeholders is not None:
                        # 占位不是命令参数：按不带参数的命令执行。
                        user_text = command
                        outcome = await controller.dispatch(command)
                    else:
                        user_text = _ImageInput(command + (f" {arguments}" if arguments else ""), images)
                        outcome = await controller.dispatch(submitted_text)
                    if placeholders is not None and outcome.prompt is None:
                        # 命令没有用到图片：占位与图片放回输入草稿，下一次输入仍带着该图片。
                        terminal.restore_draft(cli_clipboard.PastedText(" ".join(placeholders), images))
                    # 手动压缩不经过渲染器事件，在这里刷新状态行。
                    if command == "/compact":
                        balance.sync(force=True)
                        if status_line is not None:
                            status_line.trigger()
                    if command in {"/rename", "/session", "/resume"}:
                        idle_title = _refresh_title()
                    if command in {"/rewind", "/session"} and not outcome.resume:
                        renderer.restore_turn_metrics(getattr(agent, "session_log", None))
                    if outcome.resume:
                        # 切换到未信任的工作区时先询问；拒绝则保持原工作区（ui.md §5.7）。
                        target = outcome.workspace
                        if target is not None and not _same_workspace(target, workspace_dir):
                            if not await _confirm_workspace_trust(target):
                                continue
                        raise SessionSwitch(outcome.resume, outcome.config_file, outcome.workspace,
                                            previous_session=session, settings_reopen=outcome.settings_reopen,
                                            replay_history=outcome.replay_history,
                                            reload_tools=outcome.reload_tools)
                    if outcome.exit:
                        break
                    if outcome.prompt is not None:
                        # 命令提示自带图片时用自带的（如 /retry 重发上一轮），否则沿用本次提交的图片。
                        user_text = _ImageInput(outcome.prompt, _input_images(outcome.prompt) or images)
                        command_invocation = outcome.command_invocation
                        explicit_skill_invocation = outcome.explicit_skill_invocation
                    elif outcome.handled:
                        continue
                    elif user_text == "/clear":
                        raise controller.new_conversation(submitted_text, account=balance.account_snapshot)
                    elif user_text == "/clear_all":
                        count = await _clear_cli_history(session)
                        if sandbox_mode:
                            await JupyterSandboxTool.shutdown_all()
                        controller.last_prompt = None
                        controller.last_attachments = ()
                        controller._context_cache_key = None
                        print(f"Cleared {count} conversation messages")
                        if status_line is not None:
                            status_line.trigger()
                        continue
                    elif user_text == "/history":
                        for message in agent.messages:
                            role = getattr(message.role, "value", str(message.role))
                            if role != "system" and message.content:
                                print(f"\n{role}: {message.content}")
                        continue
                    elif user_text == "/stats":
                        print_stats(agent, session_start)
                        continue
                    elif user_text in {"/sandbox_status", "/sandbox"}:
                        tool = next((tool for tool in agent.tools.values() if isinstance(tool, SandboxStatusTool)), None)
                        if tool is None:
                            print("Python sandbox is disabled")
                        else:
                            result, _ = await invoke_tool_with_permissions(tool, {})
                            print(result.content if result.success else result.error)
                        continue
                    elif user_text == "/log" or user_text.startswith("/log "):
                        parts = user_text.split(maxsplit=1)
                        if len(parts) == 1:
                            show_log_directory(open_file_manager=True)
                        else:
                            read_log_file(parts[1].strip("\"'"))
                        continue
                    elif user_text == "/goal" or user_text.startswith("/goal "):
                        handle_goal_command(agent, user_text)
                        save_goal()
                        continue
                    elif user_text == "/memory" or user_text.startswith("/memory "):
                        if user_text != "/memory review" or not uses_local_memory(session.memory_manager):
                            print("/memory review requires the local memory backend")
                            continue
                        from box_agent.cli_memory_proposal import CLIMemoryProposalNegotiator
                        from box_agent.events import MemoryProposalEvent, MemoryPromotionCandidate
                        manager = session.memory_manager
                        entries = await asyncio.to_thread(manager.list_promotion_candidates,
                            hit_threshold=session.config.agent.memory_promotion_hit_threshold, cooldown_days=0)
                        if entries:
                            await asyncio.to_thread(manager.mark_proposed, [entry.id for entry in entries])
                            event = MemoryProposalEvent(candidates=tuple(MemoryPromotionCandidate(
                                entry_id=entry.id, content=entry.content, hits=entry.hits, confidence=entry.confidence,
                            ) for entry in entries))
                            async with terminal.pause():
                                with suspend_screen(exclusive=True):
                                    await CLIMemoryProposalNegotiator(manager).negotiate(event)
                        else:
                            print("No memory candidates")
                        continue
                    elif resolve_explicit_skill_invocation(session.skill_loader, user_text) is None:
                        print(f"Unknown command: {visible_command(user_text)}. Type /help.")
                        continue

                await _complete_cli_mcp_loading(session, mcp_task)
                mcp_task = None
                selection_text = ("\n".join(block["text"] for block in command_invocation["expandedInput"]["blocks"]
                                           if block["type"] == "text") if command_invocation else user_text)
                await select_skills(selection_text)
                filter_skills(selection_text)
                prepared = prepare_input(user_text, workspace_dir, controller.attachments,
                    images=_input_images(user_text),
                    extra_allowed_directories=session.agent._input_allowed_directories)
                if command_invocation is not None and _input_images(user_text):
                    # 带图片的命令按同一份输入重新解析，图片随展开后的输入发给模型。
                    command_invocation = await _resolve_command_invocation(
                        workspace_dir, session, prepared)
                if first_prompt is None:
                    first_prompt = user_text
                    idle_title = _refresh_title(show=False)
                session.source_text = bind_user_source_text(agent.tools, session.source_text, user_text)
                controller.last_prompt = user_text
                controller.last_attachments = tuple(controller.attachments)
                controller.attachments.clear()
                session.cancelled = False
                if not is_command or not renderer.modern_interactive:
                    renderer.render_user_echo(submitted_text)
                renderer.activity = "thinking"
                input_task = None
                agent_task = None
                try:
                    with (
                        cli_notify.active_title(write_title, idle_title,
                                                animate=renderer.color and not renderer.prefers_reduced_motion),
                        _cli_traced_turn(trace_writer, content=user_text,
                                         desktop=session.config.agent.memory_backend_type == "desktop") as traced_turn,
                    ):
                        async with memory_user_turn(session, user_text=user_text, session_id=session_id,
                                                    turn_id=traced_turn.turn_id):
                            agent_task = asyncio.create_task(_run_session_turn(
                                session, user_message=prepared, session_id=session_id,
                                command_invocation=command_invocation,
                                explicit_skill_invocation=explicit_skill_invocation,
                                turn_id=traced_turn.turn_id, force_plan_start=session.force_plan_start,
                                current_turn_text=user_text,
                                on_result=lambda result: terminal.set_resend_hint(_request_failed(result)),
                            ))
                            session.force_plan_start = False
                            terminal.set_busy(True)
                            input_task = asyncio.create_task(terminal.read(busy=None))
                            while True:
                                done, _ = await asyncio.wait({agent_task, input_task}, return_when=asyncio.FIRST_COMPLETED)
                                if input_task in done:
                                    completed_input, input_task = input_task, None
                                    try:
                                        next_input = completed_input.result()
                                    except (EOFError, KeyboardInterrupt):
                                        if session.run_handle.is_active:
                                            await session.run_handle.cancel()
                                        await agent_task
                                        raise EOFError
                                    try:
                                        await _during_run(next_input)
                                    except (ValueError, OSError, RuntimeError) as exc:
                                        print(f"Error: {exc}")
                                    if agent_task not in done:
                                        input_task = asyncio.create_task(terminal.read(busy=None))
                                if agent_task in done:
                                    break
                            traced_turn.content = await agent_task
                            traced_turn.stop_reason = agent.last_stop_reason
                finally:
                    try:
                        if (agent_task is not None and agent_task.done()
                                and input_task is not None and not input_task.done()
                                and not controller.queued
                                and session.pending_plan_approval is None
                                and sys.exc_info()[0] is None):
                            terminal.set_busy(False)
                            idle_input_task = input_task
                        else:
                            try:
                                submitted = await terminal.finish_read(input_task)
                            except (EOFError, KeyboardInterrupt):
                                controller.queued.append("/exit")
                            else:
                                if submitted is not None:
                                    try:
                                        await _during_run(submitted)
                                    except (ValueError, OSError, RuntimeError) as exc:
                                        print(f"Error: {exc}")
                    finally:
                        if agent_task is not None and not agent_task.done():
                            if session.run_handle.is_active:
                                await session.run_handle.cancel()
                            await asyncio.gather(agent_task, return_exceptions=True)
                        # 回合成功、出错或取消都算回合结束，通知由 Notifier 按空闲判定发出。
                        notifier.turn_finished()
                        balance.sync(force=True)
                        if retry_indicator is not None:
                            retry_indicator.clear()
                        session.cancelled = False
                        renderer.activity = "ready"
                        save_goal()
                        if session.skill_scratch_dir is not None:
                            await acleanup_skill_scratch_dir(session.skill_scratch_dir)
                # 非全屏交互终端由下一条输入自行留白，避免回合之间出现两行间隙。
                if display.mode == "fullscreen" or not (renderer.modern_interactive and sys.stdout.isatty()):
                    print()
                if session.pending_plan_approval is not None and "/exit" not in controller.queued:
                    await cli_transcript.close_active_view()
                    choice = await terminal.choose_plan_approval()
                    outcome = await apply_plan_approval_choice(choice, controller)
                    if outcome.prompt is not None:
                        controller.queued.insert(0, outcome.prompt)
            except SessionSwitch as switch:
                try:
                    try:
                        submitted = await terminal.finish_read(idle_input_task)
                    except (EOFError, KeyboardInterrupt):
                        controller.queued.append("/exit")
                    else:
                        submitted = _submitted_text(submitted)
                        if submitted is not None and submitted.strip():
                            controller.queued.append(submitted)
                except BaseException as error:
                    if switch.settings_reopen is not None:
                        switch.settings_reopen.pending_input = controller.take_pending_input()
                        error.settings_reopen = switch.settings_reopen
                        await switch.settings_reopen.arollback(error, log=controller.log)
                    raise
                switch.pending_input = controller.take_pending_input()
                # 受限模式沿用既有切换规则，临时 full 授权只随同一会话重开。
                if switch.session_id == session_id or controller.settings.permission_mode != "full":
                    switch.permission_mode = controller.settings.permission_mode
                if switch.settings_reopen is not None:
                    switch.settings_reopen.pending_input = switch.pending_input
                raise
            except (EOFError, KeyboardInterrupt):
                break
            except (ValueError, KeyError, OSError, RuntimeError) as exc:
                print(f"Error: {exc}")
    _print_terminal_exit(renderer, session_id)
    return 0


def _local_terminal_command(args, workspace: Path, config_path: Path) -> int | None:
    from dataclasses import asdict
    from box_agent.agent_profiles import AgentProfile, AgentRegistry
    from box_agent.cli_settings import (declared_values, load_settings, save_settings, setting_key,
                                        validate_agent_settings_scope, validate_settings)
    from box_agent.cli_commands import auth_command, initialize_project, parse_settings_assignment, print_value
    from box_agent.session_control import SessionService

    if args.command not in {"agents", "settings", "sessions", "login", "logout", "auth", "init", "plugins", "skills", "mcp"}:
        return None
    values = list(args.arguments)
    if args.command == "mcp":
        from box_agent.mcp_configuration import manage_mcp_configuration, parse_mcp_cli_arguments
        from box_agent.project_mcp import ProjectMCPRuntime
        arguments = parse_mcp_cli_arguments(values, workspace=workspace)
        print_value(manage_mcp_configuration(workspace, protected_names=ProjectMCPRuntime.protected_names(), **arguments))
        return 0
    if args.command in {"plugins", "skills"}:
        from box_agent.cli_commands import manage_extension
        with redirect_stdout(sys.stderr):
            result = asyncio.run(manage_extension(workspace, args.command, values))
        print_value(result)
        return 0
    if args.command == "init":
        if values:
            raise ValueError("init initializes the current workspace and takes no arguments")
        print_value(initialize_project(workspace))
        return 0
    if args.command in {"login", "logout", "auth"}:
        if getattr(args, "office_auth", None):
            values = ["--office-auth", args.office_auth]
        elif getattr(args, "token", False):
            values = ["--token"]
        result = asyncio.run(auth_command(config_path, args.command, values))
        if args.command == "logout":
            save_settings({"model": None, "model_profile_revision": None, "effort": None}, workspace=workspace)
        print_value(result)
        return 0
    action = values.pop(0) if values else "list"
    if args.command == "agents":
        registry = AgentRegistry(workspace)
        if action == "list":
            print_value([asdict(profile) for profile in registry.list()])
        elif action == "show" and len(values) == 1:
            print_value(asdict(registry.get(values[0])))
        elif action == "default" and len(values) == 1:
            profile = registry.get(values[0])
            print(save_settings({"agent": profile.name}, workspace=workspace))
        elif action == "create" and len(values) == 2:
            print(registry.save(AgentProfile(name=values[0], description=values[0],
                instructions=(workspace / values[1]).read_text(encoding="utf-8"))))
        elif action == "import" and len(values) == 1:
            print_value(asdict(registry.import_file(workspace / values[0])))
        elif action == "export" and len(values) == 2:
            print(registry.export(values[0], workspace / values[1]))
        else:
            raise ValueError("agents: list | show NAME | default NAME | create NAME FILE | import FILE | export NAME FILE")
    elif args.command == "settings":
        from dataclasses import replace
        from box_agent.config import ToolsConfig

        if action in {"list", "show", "get"} or (action == "set" and values[:1] == ["enable_todo"]):
            tools = _load_config_yaml(config_path).get("tools") if config_path.is_file() else None
            if tools is not None and not isinstance(tools, dict):
                raise ValueError("tools must be a YAML mapping")
            todo_allowed = ToolsConfig(enable_todo=(tools or {}).get("enable_todo", True)).enable_todo
        if action in {"list", "show", "get"}:
            selected = load_settings(workspace)
            settings = load_settings(workspace, profile=AgentRegistry(workspace).get(selected.agent).to_dict(),
                                     yaml_permission=(config_path, tools.get("permission_mode") if tools else None))
            if not todo_allowed:
                settings = replace(settings, enable_todo=False)
        if action in {"list", "show"} and not values:
            print_value(declared_values(settings))
        elif action == "get" and len(values) == 1:
            # get 接受与 set 相同的键写法：声明键名与 CLISettings 属性名都可以。
            key = setting_key(values[0])
            declared = declared_values(settings)
            if key in declared:
                print_value(declared[key])
            elif key in settings.to_dict():
                print_value(getattr(settings, key))
            else:
                raise ValueError(f"Unknown terminal settings: {values[0]}")
        elif action == "set" and len(values) >= 2:
            key, value, scope = parse_settings_assignment(values)
            validate_settings({key: value})
            if key == "enable_todo" and value and not todo_allowed:
                raise ValueError("Todo tools are disabled by tools.enable_todo in config.yaml")
            if key == "agent":
                profile = AgentRegistry(workspace).get(value)
                validate_agent_settings_scope(profile.to_dict(), scope=scope)
            print(save_settings({key: value}, workspace=workspace, scope=scope))
        else:
            raise ValueError("settings: show | get KEY | set KEY VALUE [--project|--local]")
    else:
        service = SessionService()
        if action == "list":
            print_value([asdict(item) for item in service.list(workspace=workspace,
                                                               query=" ".join(values))])
        elif action == "exists" and len(values) == 1:
            print_value({"session_id": values[0], "exists": service.exists(values[0]),
                         "exists_including_deleted": service.exists(values[0], include_deleted=True)})
        elif action == "delete" and len(values) == 1:
            print_value(asdict(service.delete(values[0])))
        elif action in {"trash", "deleted"}:
            print_value([asdict(item) for item in service.deleted(workspace=workspace, query=" ".join(values))])
        elif action == "restore" and len(values) == 1:
            print_value(asdict(service.restore(values[0])))
        elif action == "purge" and len(values) == 2 and values[1] == "--yes":
            service.purge(values[0])
            print_value({"session_id": values[0], "purged": True})
        elif action == "purge":
            raise ValueError("Permanent removal requires: sessions purge SESSION_ID --yes")
        elif action == "rename" and len(values) >= 2:
            service.rename(values[0], " ".join(values[1:]))
        elif action == "fork" and values:
            print(service.fork(values[0], new_id=values[1] if len(values) > 1 else None))
        elif action == "export" and len(values) >= 2:
            print(service.export(values[0], workspace / values[1], format=values[2] if len(values) > 2 else "markdown"))
        elif action == "rewind" and values:
            log = service.open(values[0], cwd=workspace)
            try:
                asyncio.run(service.rewind(log, turns=int(values[1]) if len(values) > 1 else 1))
            finally:
                log.close()
        else:
            raise ValueError("sessions: list | rename ID TITLE | fork ID [NEW_ID] | export ID FILE [FORMAT] | rewind ID [TURNS] | exists ID | delete ID | trash | restore ID | purge ID --yes")
    return 0


@_cli_stderr_logging()
def main() -> int:
    """Main entry point for CLI"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            if stream.isatty():
                reconfigure(errors="replace")
            else:
                reconfigure(encoding="utf-8", errors="strict")
    # Parse command line arguments
    args = parse_args()
    from box_agent.tools.mcp_sources import _copy_servers

    try:
        if args.input_format == "stream-json":
            if args.print_prompt is None or args.output_format != "stream-json":
                raise ValueError("--input-format stream-json requires -p and --output-format stream-json")
            if args.print_prompt or args.task is not None:
                raise ValueError("--input-format stream-json cannot be combined with a prompt or --task")
        if args.max_turns is not None:
            try:
                args.max_turns = int(args.max_turns)
            except ValueError:
                raise ValueError("--max-turns must be a positive integer") from None
            if args.max_turns < 1:
                raise ValueError("--max-turns must be a positive integer")
        if args.fork_session and args.resume_session_id is None and not args.continue_session:
            raise ValueError("--fork-session requires --resume or --continue")
        args.allowed_tool_rules = parse_tool_rules(args.allowedTools)
        args.disallowed_tool_rules = parse_tool_rules(args.disallowedTools)
        extra_mcp_sources = []
        for value in args.mcp_config:
            raw = value if value.lstrip().startswith(("{", "[")) else Path(value).expanduser().read_text(encoding="utf-8")
            payload = json.loads(raw)
            if not isinstance(payload, dict) or "mcpServers" not in payload:
                raise ValueError("MCP config must contain an mcpServers object")
            extra_mcp_sources.append(_copy_servers(payload["mcpServers"], "--mcp-config"))
        from box_agent.terminal_directories import normalize_directories
        extra_allowed_directories = normalize_directories(args.add_dir, Path.cwd())
    except (OSError, ValueError, UnicodeError) as exc:
        print(f"Invalid session option: {str(exc).splitlines()[0]}", file=sys.stderr)
        return 1
    args.extra_mcp_sources = tuple(extra_mcp_sources)
    args.extra_allowed_directories = tuple(extra_allowed_directories)
    config_path = _resolve_terminal_config_path(getattr(args, "config_file", None))

    # Handle log subcommand
    if args.command == "log":
        if args.filename:
            read_log_file(args.filename)
        else:
            show_log_directory(open_file_manager=True)
        return 0

    # Handle setup subcommand
    if args.command == "setup":
        cmd_setup(config_path)
        return 0

    # Handle config subcommand
    if args.command == "config":
        get_key = args.get_key or args.key
        return cmd_config(
            edit=args.edit,
            get_key=get_key,
            set_pair=tuple(args.set_pair) if args.set_pair else None,
            list_all=args.list,
            json_output=args.json,
            show_secrets=args.show_secrets,
            config_file=config_path,
        )

    # Handle doctor subcommand
    if args.command == "doctor":
        return asyncio.run(cmd_doctor(json_output=args.json, config_file=config_path))

    # Handle install-browser subcommand
    if args.command == "install-browser":
        asyncio.run(cmd_install_browser())
        return 0

    # Trace diagnostics must remain available even when LLM config is absent.
    if args.command == "trace-viewer":
        launch_trace_viewer()
        return 0

    # Handle install-node subcommand
    if args.command == "install-node":
        cmd_install_node(version=args.version)
        return 0

    if args.command == "install-cua":
        from tarfile import TarError
        from zipfile import BadZipFile

        from box_agent.tools.cua_install import install_cua
        try:
            print("Preparing CuaDriver (reuse verified installation or download)...", flush=True)
            driver = install_cua()
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, TarError, BadZipFile) as error:
            print(f"CUA installation failed: {error}")
            return 1
        print(f"CuaDriver ready: {driver}")
        print("Installed the standalone Driver. Restart Box-Agent to use it.")
        return 0

    workspace_dir = _workspace_from_args(args)
    if args.command == "goal":
        workspace_dir.mkdir(parents=True, exist_ok=True)
        return cmd_goal(
            workspace_dir,
            action=args.action,
            text=args.text,
            evidence=args.evidence,
            progress=args.progress,
            json_output=args.json,
            session_id=getattr(args, "session_id", None),
        )

    try:
        local_status = _local_terminal_command(args, workspace_dir, config_path)
        if local_status is not None:
            return local_status
        if getattr(args, "default_agent", None) and args.task is None and getattr(args, "print_prompt", None) is None:
            from box_agent.agent_profiles import AgentRegistry
            from box_agent.cli_settings import save_settings
            profile = AgentRegistry(workspace_dir).get(args.default_agent)
            print(save_settings({"agent": profile.name}, workspace=workspace_dir))
            return 0
    except (ValueError, KeyError, OSError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    from box_agent.cli_output import MachineOutput, PlainTextStream, TextOutput
    format = getattr(args, "output_format", "text")
    if args.json and format == "text":
        format = "json"
    output = (MachineOutput(format, sys.stdout) if format != "text"
              else TextOutput(sys.stdout) if args.task is not None or getattr(args, "print_prompt", None) is not None
              else None)
    exit_code = 1
    summary = None
    with ExitStack() as streams:
        if not sys.stderr.isatty() or "NO_COLOR" in os.environ or os.environ.get("TERM") == "dumb":
            streams.enter_context(redirect_stderr(PlainTextStream(sys.stderr)))
        if output is not None:
            streams.enter_context(redirect_stdout(sys.stderr))
        elif not sys.stdout.isatty() or "NO_COLOR" in os.environ or os.environ.get("TERM") == "dumb":
            streams.enter_context(redirect_stdout(PlainTextStream(sys.stdout)))
        try:
            exit_code = _run_configured_terminal(args, workspace_dir, output, config_path=config_path)
        except KeyboardInterrupt:
            exit_code = 130
            summary = {"error": "Interrupted"}
        except Exception as exc:
            print(f"Error: {exc}", file=sys.stderr)
            exit_code = 1
            summary = {"error": str(exc)}
        if output is not None and not output.stream_input_done:
            if exit_code and output.last_result is None:
                summary = summary or {"error": "Session initialization failed; see stderr for details"}
                if not getattr(output, "input_error_reported", False):
                    output.error(summary["error"])
            output.finish(exit_code=exit_code, summary=summary)
    return exit_code


def _parse_stream_input(line: str) -> str:
    try:
        value = json.loads(line)
    except json.JSONDecodeError as exc:
        raise ValueError("Invalid stream-json input") from exc
    if not isinstance(value, dict) or value.get("type") != "user":
        raise ValueError("Invalid stream-json user message")
    message = value.get("message")
    if not isinstance(message, dict) or message.get("role") != "user" or "content" not in message:
        raise ValueError("Invalid stream-json user message")
    content = message["content"]
    if isinstance(content, str):
        return content
    if not isinstance(content, list) or any(
        not isinstance(block, dict) or block.get("type") != "text" or not isinstance(block.get("text"), str)
        for block in content
    ):
        raise ValueError("Invalid stream-json content")
    return "\n".join(block["text"] for block in content)


def _read_print_stdin(has_prompt: bool, verbose: bool) -> str:
    ready = threading.Event()
    chunks: list[bytes] = []
    errors: list[Exception] = []
    try:
        fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        return sys.stdin.read().replace("\r\n", "\n").replace("\r", "\n")
    stop = threading.Event()
    limit = 16 * 1024 * 1024

    def read_stdin() -> None:
        try:
            size = 0
            while chunk := os.read(fd, 65536):
                if stop.is_set():
                    break
                size += len(chunk)
                if size > limit:
                    raise ValueError("stdin exceeds 16 MiB limit")
                chunks.append(chunk)
                ready.set()
        except Exception as exc:
            errors.append(exc)
        finally:
            ready.set()

    reader = threading.Thread(target=read_stdin, daemon=True)
    reader.start()
    if not ready.wait(3 if has_prompt else None):
        stop.set()
        if verbose:
            print("No stdin data received within 3 seconds; continuing with TEXT.", file=sys.stderr)
        return ""
    reader.join()
    if errors:
        raise errors[0]
    return b"".join(chunks).decode("utf-8", "strict").replace("\r\n", "\n").replace("\r", "\n")


def _run_configured_terminal(args, workspace_dir: Path, output, *, config_path: Path | None = None) -> int:
    from box_agent.cli_commands import SessionSwitch
    from box_agent.session_control import SessionService

    if getattr(args, "default_agent", None):
        from box_agent.agent_profiles import AgentRegistry
        from box_agent.cli_settings import save_settings
        profile = AgentRegistry(workspace_dir).get(args.default_agent)
        print(save_settings({"agent": profile.name}, workspace=workspace_dir), file=sys.stderr)

    task = args.task
    print_prompt = getattr(args, "print_prompt", None)
    if print_prompt is not None and args.input_format != "stream-json":
        if task is not None:
            raise ValueError("Use either --task or --print")
        piped = _read_print_stdin(bool(print_prompt), bool(args.verbose)) if not sys.stdin.isatty() else ""
        piped = piped.rstrip("\n")
        task = "\n\n".join(part for part in (piped, print_prompt) if part)
        if not task:
            raise ValueError("--print needs a prompt or piped input")
    if output is not None and task is None and args.input_format != "stream-json":
        raise ValueError("JSON output requires --print or --task")

    resume_session_id = getattr(args, "resume_session_id", None)
    if resume_session_id is not None and getattr(args, "session_id", None) is not None:
        raise ValueError("Use either --resume or --session-id")
    session_id = resume_session_id if resume_session_id is not None else getattr(args, "session_id", None)
    if session_id == "latest" or getattr(args, "continue_session", False):
        session_id = SessionService().latest(workspace_dir)
        if session_id is None:
            raise ValueError("No saved session exists in this workspace")
    if session_id:
        sessions = SessionService()
        if sessions.exists(session_id, include_deleted=True) and not sessions.exists(session_id):
            raise ValueError("Session is in the recycle directory. Run `box-agent sessions restore SESSION_ID` first.")
        if resume_session_id is not None or sessions.exists(session_id):
            info = sessions.info(session_id)
            saved_workspace = Path(info.cwd)
            if getattr(args, "workspace", None) and saved_workspace.resolve() != workspace_dir.resolve():
                raise ValueError(f"Session belongs to {saved_workspace}. Resume without --workspace, or use /workspace PATH to start a new session.")
            session_id, workspace_dir = info.session_id, saved_workspace

    # Ensure user config exists; run setup wizard on first launch
    explicit_config = getattr(args, "config_file", None)
    config_path = config_path or _resolve_terminal_config_path(explicit_config)
    if not config_path.exists() and explicit_config is None:
        config_path = _resolve_terminal_config_path(create=True)
    try:
        config_check = Config.from_yaml(config_path)
        from box_agent.config import HOSTED_GATEWAY_API_KEY_PLACEHOLDER
        unconfigured = config_check.llm.api_key in ("YOUR_API_KEY_HERE", "")
        if config_check.llm.api_key == HOSTED_GATEWAY_API_KEY_PLACEHOLDER:
            from box_agent.terminal_auth import auth_status
            credentials = auth_status(config_check)
            unconfigured = (not credentials["credential_present"]
                            or credentials["status"] == "expired" and not credentials["refresh_available"])
        if unconfigured:
            if task is not None or args.input_format == "stream-json" or not sys.stdin.isatty():
                print("No usable login is available. Sign in to Office Raccoon, then run `box-agent login`; use `box-agent setup` for another provider.", file=sys.stderr)
                return 1
            print(f"{Colors.BRIGHT_CYAN}First-time setup detected. Let's configure Box Agent.{Colors.RESET}\n")
            selected_config = run_setup_wizard(config_path)
            if selected_config is None:
                return 1
            config_path = selected_config
    except Exception as exc:
        if explicit_config or task is not None or args.input_format == "stream-json" or not sys.stdin.isatty():
            print(f"Cannot load configuration {config_path}: {exc}", file=sys.stderr)
            return 1
        # Config can't be parsed or key is missing — run wizard
        print(f"{Colors.BRIGHT_CYAN}First-time setup detected. Let's configure Box Agent.{Colors.RESET}\n")
        selected_config = run_setup_wizard(config_path)
        if selected_config is None:
            return 1
        config_path = selected_config

    # Ensure workspace directory exists
    workspace_dir.mkdir(parents=True, exist_ok=True)
    try:
        registry = WorkspaceRegistry()
        requested_workspace_type = getattr(args, "workspace_type", None)
        if requested_workspace_type:
            registry.set(workspace_dir, requested_workspace_type)
        workspace_profile = registry.get(workspace_dir)
    except WorkspaceRegistryError as exc:
        print(f"{Colors.RED}❌ Workspace config error: {exc}{Colors.RESET}")
        return 1
    if args.fork_session:
        session_id = sessions.fork(session_id)
    if args.input_format == "stream-json":
        reconfigure = getattr(sys.stdin, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="strict")
    # Run the agent (config always loaded from package directory)
    options = {key: getattr(args, key, None) for key in (
        "agent", "model", "model_profile_revision", "effort", "permission_mode", "auto_compact",
        "compact_threshold", "token_budget", "execution_profile", "theme", "verbose",
        "max_turns", "append_system_prompt",
    )}
    options["extra_mcp_sources"] = args.extra_mcp_sources
    options["extra_allowed_directories"] = args.extra_allowed_directories
    options["allowed_tool_rules"] = args.allowed_tool_rules
    options["disallowed_tool_rules"] = args.disallowed_tool_rules
    if getattr(args, "approve_plan", False):
        options["approve_plan"] = True
    initial_goal = args.goal
    force_plan_start = args.force_plan_start
    attachments = tuple(getattr(args, "attach", ()))
    pending_input = None
    settings_reopen = None
    failed_reopen = None
    replay_history = True
    settings_reload = False
    transcript = cli_transcript.Transcript()
    # 会话累计器按会话 ID 保留：同一会话重开沿用旧累计，切到别的会话重新计数。
    usage_accumulators: dict[str, UsageAccumulator] = {}
    verify_api = not args.no_verify_api
    while True:
        try:
            status = asyncio.run(
                run_agent(
                    workspace_dir,
                    task=task,
                    initial_goal=initial_goal,
                    session_id=session_id,
                    sandbox_mode=not args.no_sandbox,
                    verify_api=verify_api,
                    json_summary=args.json,
                    deep_think=args.deep_think,
                    force_plan_start=force_plan_start,
                    goal_autopilot_enabled=not args.no_goal_autopilot,
                    cli_options=options,
                    output=output,
                    attachments=attachments,
                    config_file=config_path,
                    pending_input=pending_input,
                    settings_reopen=settings_reopen,
                    stream_input=args.input_format == "stream-json",
                    replay_history=replay_history,
                    settings_reload=settings_reload,
                    transcript=transcript,
                    usage_accumulators=usage_accumulators,
                )
            )
        except SessionSwitch as switch:
            # 只重载原会话的工具不需要额外的模型探测请求。
            settings_reload = switch.same_session and switch.reload_tools
            verify_api = not args.no_verify_api and not settings_reload
            replay_history = switch.replay_history
            # 首个交互会话的 ID 在 run_agent 内生成；这里的 session_id 可能仍是 None。
            if not switch.same_session:
                transcript = cli_transcript.Transcript()
            session_id = switch.session_id
            if switch.config_file is not None:
                config_path = switch.config_file
            if switch.workspace is not None:
                workspace_dir = switch.workspace
            options = {"extra_mcp_sources": args.extra_mcp_sources,
                       "extra_allowed_directories": switch.extra_allowed_directories,
                       "project_service_snapshot": switch.project_services,
                       "allowed_tool_rules": args.allowed_tool_rules,
                       "disallowed_tool_rules": args.disallowed_tool_rules,
                       "max_turns": args.max_turns,
                       "append_system_prompt": args.append_system_prompt,
                       "permission_mode": switch.permission_mode or getattr(args, "permission_mode", None)}
            initial_goal = None
            force_plan_start = False
            attachments = ()
            pending_input = switch.pending_input
            settings_reopen = switch.settings_reopen
            failed_reopen = None
            continue
        except BaseException as error:
            if settings_reopen is None or settings_reopen.settled:
                if failed_reopen is not None:
                    error.settings_reopen = failed_reopen
                raise
            failure = error
        else:
            if settings_reopen is None or settings_reopen.settled:
                return status
            failure = RuntimeError(f"Session initialization failed with exit status {status}")
        from box_agent.settings_store import SettingsConflictError

        failed_reopen, settings_reopen = settings_reopen, None
        settings_reload = False
        if failed_reopen.pending_input is not None and failed_reopen.pending_input.reopen_notice:
            # 恢复原会话时保留输入，但不能宣告已回滚的设置生效。
            from dataclasses import replace
            failed_reopen.pending_input = replace(failed_reopen.pending_input, reopen_notice=None)
        pending_input = failed_reopen.pending_input
        try:
            asyncio.run(failed_reopen.arollback(failure))
        except SettingsConflictError as conflict:
            print(f"Model reset rollback: {conflict}", file=sys.stderr)
        except BaseException as cleanup_error:
            cleanup_error.settings_reopen = failed_reopen
            raise
        if not isinstance(failure, Exception):
            failure.settings_reopen = failed_reopen
            raise failure
        print(f"Model reset could not reopen the session: {failure}. Restoring the previous session.", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
