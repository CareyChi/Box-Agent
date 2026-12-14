"""Shared names, aliases and descriptions for terminal commands."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class CommandSpec:
    name: str
    description: str
    aliases: tuple[str, ...] = ()


COMMAND_SPECS = (
    CommandSpec("/help", "Commands and keyboard shortcuts"),
    CommandSpec("/status", "Live session, model and context", ("/info",)),
    CommandSpec("/model", "Choose model or /model ID [REVISION]", ("/providers",)),
    CommandSpec("/effort", "Choose supported reasoning effort", ("/reasoning",)),
    CommandSpec("/agent", "Choose the main-session agent", ("/profile",)),
    CommandSpec("/agents", "List, create, import, export, or set default agent"),
    CommandSpec("/settings", "Show, get, or set terminal defaults", ("/config",)),
    CommandSpec("/permissions", "Choose a permission mode or manage rules list/reload/approve/revoke"),
    CommandSpec("/compact", "Compact context, optionally with focus instructions", ("/summary",)),
    CommandSpec("/context", "Context usage; all, auto on/off, threshold or budget"),
    CommandSpec("/autocompact", "Choose this model's auto-compact window"),
    CommandSpec("/cost", "Reported usage and cache tokens", ("/usage",)),
    CommandSpec("/tokens", "Context and API token counts"),
    CommandSpec("/cache", "Provider-reported cache usage"),
    CommandSpec("/resume", "Choose a saved session or resume ID"),
    CommandSpec("/continue", "Resume most recent workspace session"),
    CommandSpec("/session", "List, new, use, rename, fork, rewind, or export sessions"),
    CommandSpec("/rename", "Rename the current session"),
    CommandSpec("/branch", "Fork the current session"),
    CommandSpec("/rewind", "Rewind conversation turns; list or restore code/conversation/both checkpoints"),
    CommandSpec("/export", "Export markdown or JSON transcript"),
    CommandSpec("/mcp", "List, add, remove, enable, disable, reconnect MCP servers"),
    CommandSpec("/computer-use", "Computer use status, enable, disable, start, probe", ("/cua",)),
    CommandSpec("/skills", "List, show, install, uninstall, reload or invoke local/project skills"),
    CommandSpec("/hooks", "Manage Python hooks or commands list/reload/approve/revoke"),
    CommandSpec("/plugins", "Manage native Python plugin packages and bundled capabilities", ("/plugin",)),
    CommandSpec("/tasks", "Read tasks; add TEXT, done ID, or set JSON", ("/todos",)),
    CommandSpec("/plan", "Read plan; on/off or plan a task with approval"),
    CommandSpec("/approve", "Approve the pending plan and continue execution"),
    CommandSpec("/deny", "Reject the pending plan"),
    CommandSpec("/tools", "List tools currently exposed in this session"),
    CommandSpec("/login", "Use local Office login, import credentials, or enter a token privately"),
    CommandSpec("/logout", "Remove terminal login credentials"),
    CommandSpec("/auth", "Login status or refresh"),
    CommandSpec("/attach", "Attach a workspace file to the next message"),
    CommandSpec("/image", "Attach a workspace image"),
    CommandSpec("/files", "List pending file/image attachments"),
    CommandSpec("/detach", "Clear pending attachments"),
    CommandSpec("/theme", "Set auto, dark, light or plain theme", ("/color",)),
    CommandSpec("/tui", "Show or switch the terminal renderer: fullscreen or default"),
    CommandSpec("/tool-details", "Toggle full tool output"),
    CommandSpec("/keybindings", "Keyboard shortcuts"),
    CommandSpec("/diff", "Show the workspace git diff"),
    CommandSpec("/git", "Read git status, diff, log, or branch"),
    CommandSpec("/workspace", "Show workspace or open PATH as a new session"),
    CommandSpec("/add-dir", "List or add session-only accessible directories", ("/adddir",)),
    CommandSpec("/copy", "Copy the latest visible assistant response"),
    CommandSpec("/terminal-setup", "Diagnose terminal capabilities and existing key bindings"),
    CommandSpec("/stop", "Cancel the active run"),
    CommandSpec("/steer", "Deliver new instructions to the active run"),
    CommandSpec("/queue", "Show, clear, or remove queued messages"),
    CommandSpec("/retry", "Repeat the last user request"),
    CommandSpec("/clear", "Clear conversation, preserving the original system prompt", ("/new", "/clear(new)")),
    CommandSpec("/clear_all", "Clear conversation and sandbox state"),
    CommandSpec("/history", "Show conversation history"),
    CommandSpec("/stats", "Session statistics"),
    CommandSpec("/sandbox", "Inspect the Python sandbox", ("/sandbox_status",)),
    CommandSpec("/log", "Open diagnostic logs"),
    CommandSpec("/goal", "Manage the durable workspace goal"),
    CommandSpec("/memory", "Review memory or instructions list/show/set"),
    CommandSpec("/exit", "Save and exit", ("/quit", "/q")),
    CommandSpec("/version", "Show the Box Agent version"),
    CommandSpec("/doctor", "Run environment and connectivity diagnostics"),
    CommandSpec("/init", "Inspect the project and write tailored AGENTS.md guidance"),
    CommandSpec("/review", "Review the current changes through the agent"),
    CommandSpec("/security-review", "Review security-sensitive changes through the agent"),
    CommandSpec("/commit", "Ask the agent to prepare and commit the requested changes"),
    CommandSpec("/test", "Run the project-relevant tests"),
    CommandSpec("/lint", "Run the project linter"),
    CommandSpec("/build", "Build the project"),
    CommandSpec("/explain", "Explain selected code"),
    CommandSpec("/fix", "Investigate and fix an issue"),
    CommandSpec("/refactor", "Refactor with focused verification"),
    CommandSpec("/docs", "Create or update project documentation"),
    CommandSpec("/pr", "Prepare a pull request draft from the actual changes"),
    CommandSpec("/issue", "Investigate and prepare an issue draft with evidence"),
    CommandSpec("/teleport", "Search local workspace paths and contents without a model call"),
    CommandSpec("/debug-tool-call", "Inspect the latest effective tool call and its matching result"),
    CommandSpec("/setup", "Configure Office login or an API provider"),
    CommandSpec("/fast", "Toggle the fast execution profile"),
    CommandSpec("/budget", "Set a context token budget"),
    CommandSpec("/output-style", "Choose compact or verbose tool output"),
)

COMMAND_ALIASES = {alias: spec.name for spec in COMMAND_SPECS for alias in spec.aliases}
COMMANDS = {
    name: spec.description if name == spec.name else f"{spec.description} (alias for {spec.name})"
    for spec in COMMAND_SPECS for name in (spec.name, *spec.aliases)
}

# 这只是空查询的快捷入口，不影响命令注册、别名、帮助和按名称查找。
CONTEXT_COMMANDS = frozenset({
    "/plan", "/approve", "/deny", "/files", "/detach", "/copy", "/queue", "/retry",
})
QUICK_COMMANDS = CONTEXT_COMMANDS | frozenset({
    "/help", "/status", "/model", "/effort", "/agent", "/agents", "/settings", "/permissions",
    "/compact", "/context", "/autocompact", "/cost", "/resume", "/session", "/rewind", "/export",
    "/mcp", "/skills", "/tasks", "/theme", "/add-dir", "/clear", "/memory", "/exit", "/review",
})
RUN_COMMANDS = ("/queue", "/steer", "/stop")
REQUIRES_ARGUMENT = frozenset({
    "/rename", "/attach", "/image", "/steer", "/teleport", "/budget", "/output-style",
})


def command_label(command: str) -> str:
    """菜单可以显示别名，但补全和提交仍使用可执行命令。"""
    return "/clear(new)" if command == "/clear" else command


def canonical_command(command: str) -> str:
    name = command.lower()
    return COMMAND_ALIASES.get(name, name)


def split_command(text: str) -> tuple[str, str]:
    parts = text.strip().split(maxsplit=1)
    return (canonical_command(parts[0]), parts[1] if len(parts) > 1 else "") if parts else ("", "")


def command_entries(commands: Mapping[str, str] = COMMANDS) -> tuple[CommandSpec, ...]:
    """Project a supplied command mapping without inferring aliases from prose."""
    return tuple(
        CommandSpec(name, description, tuple(alias for alias, target in COMMAND_ALIASES.items()
                                            if target == name and alias in commands))
        for name, description in commands.items()
        if COMMAND_ALIASES.get(name) not in commands
    )
