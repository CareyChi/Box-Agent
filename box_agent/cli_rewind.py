"""回退菜单（U20、U34，ui.md §5.7）。

两屏：提示列表 → 恢复或部分摘要。提示取自会话持久记录里的用户回合，
回退计数与 SessionService.rewind(turns)、checkpoints(..., turns=N) 完全一致；
含代码恢复的动作只在所选提示之后确有可恢复的检查点时出现。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Sequence

from .cli_input import PanelTab
from .context_control import can_summarize_prompt
from .session_history import effective_events
from .utils import truncate_with_ellipsis

if TYPE_CHECKING:
    from .cli_commands import CommandOutcome

__all__ = [
    "ACTION_BOTH",
    "ACTION_CANCEL",
    "ACTION_CODE",
    "ACTION_CONVERSATION",
    "ACTION_SUMMARIZE_FROM",
    "ACTION_SUMMARIZE_UP_TO",
    "CODE_WARNING",
    "CONVERSATION_NOTE",
    "CURRENT_ITEM",
    "MENU_HINT",
    "NOTHING_TO_REWIND",
    "NO_PROMPT",
    "RESTORE_HEADER",
    "RESTORE_HINT",
    "REWIND_DESCRIPTION",
    "REWIND_TITLE",
    "RewindPrompt",
    "action_rows",
    "change_summary",
    "code_note",
    "prompt_rows",
    "restore_lines",
    "rewind_menu",
    "turn_prompts",
]


REWIND_TITLE = "Rewind"
REWIND_DESCRIPTION = "Restore the code and/or conversation to the point before…"
RESTORE_HEADER = "Restore to the point before you sent this message:"
CONVERSATION_NOTE = "The conversation goes back to before this message."
CODE_WARNING = "⚠ Shell and external changes are not undone."
NOTHING_TO_REWIND = "Nothing to rewind to yet."
NO_PROMPT = "(no prompt)"
CURRENT_ITEM = "(current)"
MENU_HINT = "↑/↓ to navigate · enter to continue · esc to cancel"
RESTORE_HINT = "enter to confirm · esc to go back"

ACTION_BOTH = "Restore code and conversation"
ACTION_CONVERSATION = "Restore conversation"
ACTION_CODE = "Restore code"
ACTION_SUMMARIZE_FROM = "Summarize from here"
ACTION_SUMMARIZE_UP_TO = "Summarize up to here"
ACTION_CANCEL = "Never mind"

# 选择器的边框与行首序号占用 8 列，正文按剩余宽度截断。
_LABEL_MARGIN = 8

# 列表项 id：末项是当前位置，改动摘要行挂在所属提示之后。
_CURRENT_ID = "current"
_FILES_SUFFIX = ":files"

# 检查点处于这些状态时才可恢复；其余状态会让代码恢复报 CHECKPOINT_UNAVAILABLE。
_RESTORABLE_STATES = {"ready", "restored", "conflicted"}


@dataclass(frozen=True)
class RewindPrompt:
    """一条可回退的用户提示。

    index 是提示在列表中的序号（从 0 开始）；turns 是回到该提示之前需要回退的回合数，
    与 SessionService.rewind(turns) 的计数一致；has_code 表示该提示之后的文件改动可以恢复；
    changed_files 是这些改动的文件路径，用于列表里的改动摘要与第二屏的说明。
    """

    index: int
    text: str
    turns: int
    has_code: bool
    changed_files: tuple[str, ...] = ()

    @property
    def identifier(self) -> str:
        return str(self.index)


def _content_text(content: Any) -> str:
    """用户消息正文：字符串或内容块列表。"""

    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(block.get("text", "") for block in content
                       if isinstance(block, dict))
    return ""


def turn_prompts(events: list[dict[str, Any]]) -> list[str]:
    """按回合顺序取出每条用户提示的正文。

    回合计数以 turn/start 事件为准，与 SessionService.rewind 的切点一致；
    提示是该回合开始前最后一条用户消息，运行时注入与压缩产生的消息不计。
    """

    prompts: list[str] = []
    pending = ""
    for event in effective_events(list(events)):
        kind = event["type"]
        if kind == "user/message":
            data = event.get("data")
            if not isinstance(data, dict) or data.get("source") == "runtime":
                continue
            if data.get("compaction_node") is not None:
                continue
            content = _content_text(data.get("content"))
            if content:
                pending = content
        elif kind == "turn/start":
            prompts.append(pending)
            pending = ""
    return prompts


def change_summary(files: Sequence[str]) -> str:
    """改动摘要：单个文件给路径，多个文件给数量与路径。"""

    if not files:
        return ""
    if len(files) == 1:
        return files[0]
    return f"{len(files)} files: {', '.join(files)}"


def code_note(files: Sequence[str]) -> str:
    """第二屏的代码改动说明。"""

    return f"The code will be restored in {change_summary(files)}."


def prompt_rows(prompts: Sequence[RewindPrompt], *, width: int = 80) -> list[tuple[str, str]]:
    """第一屏列表项：提示首行；有文件改动时下一行是改动摘要；末项是当前位置。"""

    limit = max(10, width - _LABEL_MARGIN)
    rows: list[tuple[str, str]] = []
    for prompt in prompts:
        lines = prompt.text.splitlines()
        text = lines[0] if lines else ""
        rows.append((prompt.identifier, truncate_with_ellipsis(text or NO_PROMPT, limit)))
        if prompt.changed_files:
            summary = truncate_with_ellipsis(change_summary(prompt.changed_files), limit)
            rows.append((f"{prompt.identifier}{_FILES_SUFFIX}", summary))
    rows.append((_CURRENT_ID, CURRENT_ITEM))
    return rows


def action_rows(*, has_code: bool, can_summarize: bool = True) -> list[tuple[str, str]]:
    """仅显示可用的代码恢复和摘要动作；会话回退不依赖当前上下文。"""

    rows: list[tuple[str, str]] = []
    if has_code:
        rows.append(("both", ACTION_BOTH))
    rows.append(("conversation", ACTION_CONVERSATION))
    if has_code:
        rows.append(("code", ACTION_CODE))
    if can_summarize:
        rows.append(("from", ACTION_SUMMARIZE_FROM))
        rows.append(("up_to", ACTION_SUMMARIZE_UP_TO))
    rows.append(("cancel", ACTION_CANCEL))
    return rows


def restore_lines(result: dict[str, Any]) -> list[str]:
    """代码恢复的结果：状态、涉及的文件与告警。"""

    lines = [f"State: {result.get('state', 'unknown')}"]
    code = result.get("code")
    if code:
        lines.append(f"Code: {code}")
    paths = [entry["path"] for entry in result.get("conflicts", [])
             if isinstance(entry, dict) and entry.get("path")]
    if not paths:
        paths = [entry["path"] for entry in result.get("files", [])
                 if isinstance(entry, dict) and entry.get("path")]
    if paths:
        lines.append("Files:")
        lines.extend(f"  {path}" for path in paths)
    lines.extend(f"Warning: {warning}" for warning in result.get("warnings", []))
    return lines


def _terminal_width(terminal: Any) -> int:
    """终端列宽；取不到时按 80 列处理。"""

    columns = getattr(terminal, "columns", None)
    if callable(columns):
        return max(20, columns())
    return 80


async def _checkpoint_rows(controller: Any, starts: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """回合序号 → 检查点行；没有检查点的回合不在结果里。"""

    listing = await controller.sessions.checkpoints(controller.session, action="list")
    rows = listing.get("checkpoints", []) if isinstance(listing, dict) else []
    by_start = {row.get("start_seq"): row for row in rows if isinstance(row, dict)}
    return {index: by_start[event["seq"]]
            for index, event in enumerate(starts) if event["seq"] in by_start}


def _code_state(rows: dict[int, dict[str, Any]], index: int, total: int) -> tuple[bool, tuple[str, ...]]:
    """范围内的代码可恢复性与改动文件。

    代码恢复要覆盖范围内的每个回合，范围内缺检查点的回合会让恢复报
    CHECKPOINT_UNAVAILABLE，所以只有每个回合都有可用检查点时才提供代码动作。
    """

    files: list[str] = []
    restorable = True
    for turn in range(index, total):
        row = rows.get(turn)
        if row is None or row.get("state") not in _RESTORABLE_STATES:
            restorable = False
        if row is None:
            continue
        for entry in row.get("files", []):
            path = entry.get("path") if isinstance(entry, dict) else None
            if path and path not in files:
                files.append(path)
    return restorable, tuple(files)


async def _prompts(controller: Any) -> list[RewindPrompt]:
    """本会话可回退的用户提示，按时间顺序排列。"""

    log = controller.log
    if log is None:
        return []
    events = list(log.events)
    active = effective_events(events)
    starts = [event for event in active if event["type"] == "turn/start"]
    if not starts:
        return []
    texts = turn_prompts(events)
    total = len(starts)
    rows = await _checkpoint_rows(controller, starts)
    prompts: list[RewindPrompt] = []
    for index in range(total):
        restorable, files = _code_state(rows, index, total)
        prompts.append(RewindPrompt(index=index, text=texts[index], turns=total - index,
                                     has_code=restorable and bool(files), changed_files=files))
    return prompts


def _prompt_by_id(prompts: Sequence[RewindPrompt], selected: str) -> RewindPrompt | None:
    """按列表项 id 取提示；改动摘要行与它所属的提示是同一条。"""

    index = selected.split(":", 1)[0]
    return next((item for item in prompts if item.identifier == index), None)


async def _choose_action(controller: Any, prompt: RewindPrompt, *, width: int) -> str | None:
    """第二屏：所选提示的恢复动作；Esc 回到第一屏。"""

    lines = prompt.text.splitlines()
    head = truncate_with_ellipsis(lines[0] if lines else NO_PROMPT, width)
    description = [RESTORE_HEADER, f"│ {head}", CONVERSATION_NOTE]
    if prompt.has_code:
        description.append(code_note(prompt.changed_files))
        description.append(CODE_WARNING)
    can_summarize = await can_summarize_prompt(controller.session, prompt.turns)
    return await controller.terminal.choose(
        REWIND_TITLE, action_rows(has_code=prompt.has_code, can_summarize=can_summarize),
        description=description, hint=RESTORE_HINT)



async def _apply(controller: Any, prompt: RewindPrompt, action: str) -> "tuple[CommandOutcome, str | None]":
    """执行动作；返回结果与要放回输入框的原提示。"""

    from .cli_commands import CommandOutcome

    terminal = controller.terminal
    if action in {"from", "up_to"}:
        compacted = await controller.run_manual_compaction(turns=prompt.turns, direction=action)
        return CommandOutcome(), prompt.text if compacted and action == "from" else None
    if action == "conversation":
        try:
            await controller.sessions.rewind(controller.session, turns=prompt.turns)
        except (ValueError, RuntimeError) as error:
            await terminal.show_panel(
                REWIND_TITLE, [PanelTab("Rewind", lines=[f"Error: {error}"])])
            return CommandOutcome(), None
        print("Conversation rewound; workspace files are unchanged")
        return CommandOutcome(resume=controller.session_id), prompt.text
    mode = "both" if action == "both" else "code"
    result = await controller.sessions.checkpoints(
        controller.session, action="restore", mode=mode, turns=prompt.turns)
    if result.get("state") != "restored":
        await terminal.show_panel(
            REWIND_TITLE, [PanelTab("Restore", lines=restore_lines(result))])
        return CommandOutcome(), None
    if mode == "both":
        return CommandOutcome(resume=controller.session_id), prompt.text
    return CommandOutcome(), None


async def rewind_menu(controller: Any) -> "tuple[CommandOutcome, str | None]":
    """打开回退菜单：提示列表 → 恢复动作。

    恢复会话或从所选提示起摘要后返回原提示；其余动作不回填输入框。
    """

    from .cli_commands import CommandOutcome

    terminal = controller.terminal
    width = _terminal_width(terminal)
    while True:
        prompts = await _prompts(controller)
        if not prompts:
            await terminal.show_panel(
                REWIND_TITLE, [PanelTab(REWIND_TITLE, lines=[NOTHING_TO_REWIND])])
            return CommandOutcome(), None
        rows = prompt_rows(prompts, width=width)
        selected = await terminal.choose(
            REWIND_TITLE, rows, current=_CURRENT_ID, description=[REWIND_DESCRIPTION],
            hint=MENU_HINT, numbered=False)
        if selected is None:
            return CommandOutcome(), None
        if selected == _CURRENT_ID:
            return CommandOutcome(), None
        prompt = _prompt_by_id(prompts, selected)
        if prompt is None:
            continue
        action = await _choose_action(controller, prompt, width=width)
        if action is None:
            continue
        if action == "cancel":
            return CommandOutcome(), None
        return await _apply(controller, prompt, action)
