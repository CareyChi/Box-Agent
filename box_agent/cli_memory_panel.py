"""/memory 管理面板（U18b，ui.md §5.6）。

面板只做展示与动作编排：分层项目指令的读取与写回都经 session_control 的宿主服务。
Edit 把正文副本交给 VISUAL/EDITOR 指定的编辑器（复用 cli_editor），编辑器退出后按
打开时的修订写回；修订冲突时报错且不覆盖，临时文件用后删除。
正文没有改动时不写回；改动后按来源的行尾（CRLF 或 LF）写回，
末尾换行的数量按编辑器里保留的内容补回。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

from box_agent.cli_editor import edit_text
from box_agent.cli_input import PanelTab


__all__ = [
    "EMPTY_BODY",
    "MEMORY_KEY_HINT",
    "MEMORY_TITLE",
    "NO_MEMORY",
    "READ_ONLY_MARK",
    "memory_panel",
]


MEMORY_TITLE = "Memory"
NO_MEMORY = "No memory files"
READ_ONLY_MARK = "read-only"
EMPTY_BODY = "(empty)"
# ui.md §5.6 的原文：/memory 列表的按键提示
MEMORY_KEY_HINT = "↑/↓ to navigate · enter to select · esc to close"

# 分层项目指令的两个来源范围：用户级与项目级各有固定说明，其余范围原样列出。
USER_SCOPE = "user"
WORKSPACE_SCOPE = "workspace"

VIEW = "view"
EDIT = "edit"


def _source_label(source: Mapping[str, Any]) -> str:
    """指令来源条目：用户级与项目级用固定说明，其余为 `<范围> · <路径>`；不可编辑项附 `read-only`。"""

    scope = source.get("scope") or ""
    path = source.get("path") or ""
    if scope == USER_SCOPE:
        label = f"User instructions · Saved in {path}"
    elif scope == WORKSPACE_SCOPE:
        label = f"Project instructions · Checked in at {path}"
    else:
        label = f"{scope} · {path}"
    if not source.get("editable"):
        label += f" · {READ_ONLY_MARK}"
    return label


def _memory_tab(sources: Sequence[Mapping[str, Any]]) -> PanelTab:
    """/memory 的页面：分层项目指令来源；没有来源时显示 `No memory files`。"""

    if not sources:
        return PanelTab(MEMORY_TITLE, lines=[NO_MEMORY])
    values = [(str(source.get("id")), _source_label(source)) for source in sources]
    return PanelTab(MEMORY_TITLE, values=values)


def _detail_lines(source: Mapping[str, Any]) -> list[str]:
    """指令来源详情：范围、路径与是否可编辑。"""

    return [
        f"Scope: {source.get('scope') or ''}",
        f"Path: {source.get('path') or ''}",
        f"State: {'editable' if source.get('editable') else READ_ONLY_MARK}",
    ]


def _diagnostic_messages(result: Mapping[str, Any]) -> list[str]:
    """读取结果里的诊断信息：每条一行 message。"""

    lines: list[str] = []
    for item in result.get("diagnostics") or ():
        message = item.get("message") if isinstance(item, Mapping) else str(item)
        if message:
            lines.append(str(message))
    return lines


def _normalize_newlines(text: str) -> str:
    """把行尾统一成 LF，便于比较与写回。"""

    return text.replace("\r\n", "\n").replace("\r", "\n")


def _is_unchanged(original: str, edited: str) -> bool:
    """编辑器保存的正文与原文相同：末尾换行的差异不算改动。

    edit_text 去掉文件末尾的一个换行，原文按同样规则去掉一个换行后比较。
    """

    left = _normalize_newlines(original)
    if left.endswith("\n"):
        left = left[:-1]
    return left == _normalize_newlines(edited)


def _trailing_newlines(text: str) -> int:
    """文本末尾连续换行的数量（文本须已统一成 LF）。"""

    return len(text) - len(text.rstrip("\n"))


def _write_back_content(original: str, edited: str) -> str:
    """按来源的行尾写回编辑结果：CRLF 来源保持 CRLF，LF 来源保持 LF。

    edit_text 去掉编辑器保存内容的末尾一个换行，这里按用户在编辑器里
    保留的末尾换行数量补回；编辑器里删光全部内容时写回空正文。
    """

    body = _normalize_newlines(edited)
    if not body:
        return ""
    trailing = _trailing_newlines(body)
    if trailing:
        count = trailing + 1
    else:
        count = 1 if _trailing_newlines(_normalize_newlines(original)) else 0
    body = body.rstrip("\n") + "\n" * count
    if "\r\n" in original:
        body = body.replace("\n", "\r\n")
    return body


async def _view_source(controller, source_id: str) -> None:
    """View：只读查看正文；读取诊断列在正文之前。"""

    from box_agent.session_control import manage_project_instructions

    try:
        result = await manage_project_instructions(controller.session, "read", source_id=source_id)
    except Exception as error:
        print(f"Error: {error}")
        return
    body = (result.get("content") or "").splitlines()
    lines = [*_diagnostic_messages(result), *body]
    await controller.terminal.show_panel(MEMORY_TITLE, [PanelTab("Body", lines=lines or [EMPTY_BODY])])


async def _edit_source(controller, source: Mapping[str, Any]) -> None:
    """Edit：编辑器打开正文副本，退出后按打开时的修订写回。"""

    from box_agent.session_control import manage_project_instructions

    source_id = str(source.get("id"))
    try:
        current = await manage_project_instructions(controller.session, "read", source_id=source_id)
    except Exception as error:
        print(f"Error: {error}")
        return
    content = current.get("content")
    if content is None:
        # 正文没有读到（非 UTF-8 等）：不打开编辑器，也不写回。
        for message in _diagnostic_messages(current):
            print(f"Error: {message}")
        return
    revision = current.get("revision")
    suffix = Path(str(current.get("path") or "")).suffix or ".md"
    try:
        async with controller.terminal.pause():
            from box_agent.cli_screen import suspend_screen
            with suspend_screen():
                edited = await edit_text(content, suffix=suffix)
        if _is_unchanged(content, edited):
            return
        await manage_project_instructions(controller.session, "write", source_id=source_id,
                                          content=_write_back_content(content, edited),
                                          expected_revision=revision)
        print(f"Updated {current.get('path')}")
    except Exception as error:
        print(f"Error: {error}")


async def _memory_detail(controller, source: Mapping[str, Any]) -> None:
    """详情页：View 对所有来源可用，Edit 只对可编辑来源可用。

    View 的正文面板按 Esc 回到这个详情页，详情页按 Esc 回到来源列表。
    """

    while True:
        actions = [(VIEW, "View")]
        if source.get("editable"):
            actions.append((EDIT, "Edit"))
        tabs = [PanelTab("Detail", lines=_detail_lines(source)),
                PanelTab("Actions", values=actions)]
        selected = await controller.terminal.show_panel(_source_label(source), tabs)
        if selected is None:
            return
        action = selected[1]
        if action == VIEW:
            await _view_source(controller, str(source.get("id")))
            continue
        if action == EDIT:
            await _edit_source(controller, source)
            return


async def memory_panel(controller) -> None:
    """打开 /memory 面板（ui.md §5.6）：分层项目指令来源与查看、编辑动作。"""

    from box_agent.session_control import manage_project_instructions

    while True:
        try:
            snapshot = await manage_project_instructions(controller.session)
        except Exception as error:
            print(f"Error: {error}")
            return
        sources = list(snapshot.get("sources", []))
        tab = _memory_tab(sources)
        # 空态是只读页，没有列表按键提示。
        selected = await controller.terminal.show_panel(
            MEMORY_TITLE, [tab], hint=MEMORY_KEY_HINT if tab.values else None)
        if selected is None:
            return
        source = next((item for item in sources if str(item.get("id")) == selected[1]), None)
        if source is None:
            continue
        await _memory_detail(controller, source)
