"""Read-only Git queries for the terminal command adapters."""

from __future__ import annotations

import asyncio
from pathlib import Path
import re
import subprocess
from collections.abc import Sequence


_DIFF_FLAGS = frozenset({
    "-p", "-u", "-s", "-w", "-b", "-R", "-B", "-M", "-C",
    "--patch", "--no-patch", "--raw", "--patch-with-raw", "--patch-with-stat",
    "--numstat", "--shortstat", "--summary", "--name-only", "--name-status",
    "--check", "--binary", "--full-index", "--no-color", "--no-prefix",
    "--minimal", "--patience", "--histogram", "--no-renames", "--find-copies-harder",
    "--ignore-all-space", "--ignore-space-change", "--ignore-space-at-eol",
    "--ignore-cr-at-eol", "--ignore-blank-lines", "--exit-code", "--quiet",
    "--no-ext-diff", "--no-textconv", "--text", "-a", "--pickaxe-all", "--pickaxe-regex",
})
_DIFF_VALUES = frozenset({
    "--unified", "--inter-hunk-context", "--diff-algorithm", "--anchored",
    "--word-diff-regex", "--src-prefix", "--dst-prefix", "--line-prefix",
    "--stat-width", "--stat-name-width", "--stat-count", "--diff-filter",
    "--ignore-matching-lines", "--find-object",
})
_DIFF_OPTIONAL = frozenset({
    "--stat", "--color", "--color-moved", "--color-moved-ws", "--word-diff",
    "--relative", "--abbrev", "--find-renames", "--find-copies", "--break-rewrites",
    "--ignore-submodules",
})
_HISTORY_FLAGS = frozenset({
    "--oneline", "--all", "--not", "--reverse", "--graph", "--no-decorate",
    "--first-parent", "--exclude-first-parent-only", "--follow", "--full-history",
    "--simplify-merges", "--simplify-by-decoration", "--dense", "--sparse",
    "--date-order", "--author-date-order", "--topo-order", "--parents", "--children",
    "--left-right", "--cherry", "--cherry-pick", "--cherry-mark", "--boundary",
    "--merges", "--no-merges", "--remove-empty", "--all-match", "--invert-grep",
    "--regexp-ignore-case", "--basic-regexp", "--extended-regexp", "--fixed-strings",
    "--perl-regexp", "--source", "--use-mailmap", "--no-use-mailmap", "--do-walk",
    "--no-show-signature", "-m", "-c", "--cc", "--combined-all-paths",
    "-i", "-E", "-F", "-P",
})
_HISTORY_VALUES = frozenset({
    "--max-count", "--skip", "--since", "--after", "--until", "--before",
    "--since-as-filter", "--author", "--committer", "--grep", "--grep-reflog",
    "--format", "--date", "--encoding", "--glob", "--exclude", "--exclude-hidden",
    "--min-parents", "--max-parents", "--decorate-refs", "--decorate-refs-exclude",
})
_HISTORY_OPTIONAL = frozenset({
    "--pretty", "--decorate", "--branches", "--tags", "--remotes", "--no-walk", "--ancestry-path",
})
_FLAGS = {
    "status": frozenset({"-s", "-b", "-z", "--short", "--branch", "--long", "--show-stash",
                         "--ahead-behind", "--no-ahead-behind", "--renames", "--no-renames", "--no-column"}),
    "diff": _DIFF_FLAGS | {"--cached", "--staged", "-z"},
    "log": _DIFF_FLAGS | _HISTORY_FLAGS | {"-z"},
    "show": _DIFF_FLAGS | _HISTORY_FLAGS,
    "branch": frozenset({"--list", "--all", "--remotes", "--verbose", "--show-current", "--no-color", "--no-column"}),
}
_VALUES = {
    "status": frozenset(),
    "diff": _DIFF_VALUES,
    "log": _DIFF_VALUES | _HISTORY_VALUES,
    "show": _DIFF_VALUES | _HISTORY_VALUES,
    "branch": frozenset({"--format", "--sort", "--points-at"}),
}
_OPTIONAL = {
    "status": frozenset({"--porcelain", "--untracked-files", "--ignored", "--ignore-submodules",
                         "--column", "--find-renames"}),
    "diff": _DIFF_OPTIONAL,
    "log": _DIFF_OPTIONAL | _HISTORY_OPTIONAL,
    "show": _DIFF_OPTIONAL | _HISTORY_OPTIONAL,
    "branch": frozenset({"--color", "--column", "--abbrev"}),
}
_SHORT_VALUES = {"-n": "--max-count", "-U": "--unified", "-S": "-S", "-G": "-G"}


def readonly_git_arguments(arguments: Sequence[str]) -> list[str]:
    if not arguments or arguments[0] not in _FLAGS:
        raise ValueError("/git supports read commands: status, diff, log, branch, show")
    command, *pending = arguments
    options, paths = [], []
    position = 0
    branch_patterns = "--list" in pending
    while position < len(pending):
        argument = pending[position]
        position += 1
        if argument == "--":
            paths = ["--", *pending[position:]]
            if command == "branch" and not branch_patterns:
                raise ValueError("Use /git branch --list to inspect branch patterns")
            break
        if not argument.startswith("-"):
            if command == "branch" and not branch_patterns:
                raise ValueError("Use /git branch --list to inspect branch patterns")
            options.append(argument)
            continue
        name, separator, value = argument.partition("=")
        if argument in _FLAGS[command] or name in _OPTIONAL[command]:
            options.append(argument)
            continue
        if name in _VALUES[command]:
            if not separator:
                if position == len(pending):
                    raise ValueError(f"Read-only Git option {name} requires a value")
                value = pending[position]
                position += 1
            options.append(f"{name}={value}")
            continue
        if command == "branch" and name in {"--contains", "--no-contains", "--merged", "--no-merged"}:
            if not separator and position < len(pending) and not pending[position].startswith("-"):
                value = pending[position]
                position += 1
            options.append(f"{name}={value or 'HEAD'}")
            continue
        if command == "branch" and re.fullmatch(r"-[arv]+", argument):
            options.append(argument)
            continue
        if command == "status" and (re.fullmatch(r"-[sbz]+", argument) or argument in {"-u", "-uno", "-unormal", "-uall"}):
            options.append(argument)
            continue
        short = argument[:2]
        if command in {"log", "show"} and re.fullmatch(r"-\d+", argument):
            options.append(argument)
            continue
        if ((command in {"log", "show"} and short == "-n")
                or (command in {"diff", "log", "show"} and short in {"-U", "-S", "-G"})):
            value = argument[2:]
            if not value:
                if position == len(pending):
                    raise ValueError(f"Read-only Git option {short} requires a value")
                value = pending[position]
                position += 1
            normalized = _SHORT_VALUES[short]
            options.append(f"{normalized}={value}" if normalized.startswith("--") else normalized + value)
            continue
        if command in {"diff", "log", "show"} and re.fullmatch(r"-[BMC][0-9%/]+", argument):
            options.append(argument)
            continue
        raise ValueError(f"Unsupported read-only Git option: {argument}")
    if command in {"diff", "log", "show"}:
        options.extend(("--no-ext-diff", "--no-textconv"))
    if command == "branch" and "--show-current" not in options and "--list" not in options:
        options.append("--list")
    return [command, *options, *paths]


async def read_git(workspace: Path, arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
    parsed = readonly_git_arguments(arguments)
    try:
        return await asyncio.to_thread(
            subprocess.run,
            ["git", "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false",
             "-c", "log.showSignature=false", "-c", "diff.external=", *parsed],
            cwd=workspace, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Read-only Git query timed out after 30 seconds") from exc
