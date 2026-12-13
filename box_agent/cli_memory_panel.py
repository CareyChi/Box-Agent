"""/memory 管理面板（U18b，ui.md §5.6）。

面板只做展示与动作编排：分层项目指令的读取与写回都经 session_control 的宿主服务。
Edit 把正文副本交给 VISUAL/EDITOR 指定的编辑器，编辑器退出后按打开时的修订写回；
修订冲突时报错且不覆盖，临时文件用后删除。
"""

from __future__ import annotations

import asyncio
import os
import shlex
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

from box_agent.cli_input import PanelTab


__all__ = [
    "EMPTY_BODY",
    "MEMORY_TITLE",
    "NO_MEMORY",
    "READ_ONLY_MARK",
    "editor_command",
    "memory_panel",
]


MEMORY_TITLE = "Memory"
NO_MEMORY = "No memory files"
READ_ONLY_MARK = "read-only"
EMPTY_BODY = "(empty)"

VIEW = "view"
EDIT = "edit"


def _source_label(source: Mapping[str, Any]) -> str:
    """指令来源条目：`<范围> · <路径>`，不可编辑项附 `read-only`。"""

    label = f"{source.get('scope') or ''} · {source.get('path') or ''}"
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


def editor_command() -> list[str]:
    """编辑器：VISUAL 优先，其次 EDITOR；都没有时 Windows 用记事本，其他系统用 vi。"""

    value = os.environ.get("VISUAL") or os.environ.get("EDITOR") or ""
    if value.strip():
        return _split_command(value)
    return ["notepad"] if os.name == "nt" else ["vi"]


def _split_command(value: str) -> list[str]:
    """把编辑器配置拆成命令行；Windows 保留路径里的反斜杠。"""

    if os.name == "nt":
        return [part.strip('"') for part in shlex.split(value, posix=False)]
    return shlex.split(value)


async def _view_source(controller, source_id: str) -> None:
    """View：只读查看正文。"""

    from box_agent.session_control import manage_project_instructions

    try:
        result = await manage_project_instructions(controller.session, "read", source_id=source_id)
    except Exception as error:
        print(f"Error: {error}")
        return
    body = (result.get("content") or "").splitlines() or [EMPTY_BODY]
    await controller.terminal.show_panel(MEMORY_TITLE, [PanelTab("Body", lines=body)])


async def _edit_source(controller, source: Mapping[str, Any]) -> None:
    """Edit：编辑器打开正文副本，退出后按打开时的修订写回。"""

    from box_agent.session_control import manage_project_instructions

    source_id = str(source.get("id"))
    try:
        current = await manage_project_instructions(controller.session, "read", source_id=source_id)
    except Exception as error:
        print(f"Error: {error}")
        return
    content = current.get("content") or ""
    revision = current.get("revision")
    suffix = Path(str(current.get("path") or "")).suffix or ".md"
    handle, name = tempfile.mkstemp(suffix=suffix)
    path = Path(name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(content)
        async with controller.terminal.pause():
            result = await asyncio.to_thread(subprocess.run, [*editor_command(), str(path)],
                                            check=False)
        if result.returncode != 0:
            print(f"Error: Editor exited with code {result.returncode}")
            return
        edited = path.read_text(encoding="utf-8")
        if edited == content:
            return
        await manage_project_instructions(controller.session, "write", source_id=source_id,
                                           content=edited, expected_revision=revision)
        print(f"Updated {current.get('path')}")
    except Exception as error:
        print(f"Error: {error}")
    finally:
        path.unlink(missing_ok=True)


async def _memory_detail(controller, source: Mapping[str, Any]) -> None:
    """详情页：View 对所有来源可用，Edit 只对可编辑来源可用。"""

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
    elif action == EDIT:
        await _edit_source(controller, source)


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
        selected = await controller.terminal.show_panel(MEMORY_TITLE, [tab])
        if selected is None:
            return
        source = next((item for item in sources if str(item.get("id")) == selected[1]), None)
        if source is None:
            continue
        await _memory_detail(controller, source)
