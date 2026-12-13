"""`/tasks` 后台任务面板（U21，ui.md §5.7）。

面板只做显示与按键：后台 shell 列表读自 BackgroundShellManager，
Stop 走 BackgroundShellManager.terminate；进程生命周期不由这里管理。

两屏：后台 shell 列表 → 单个任务的详情；`x` 停止运行中的任务，`←` 从详情回到
列表，详情页的 Enter、Space 与 Esc 一样关闭面板。面板内容是打开或操作后的一次快照，
不做定时刷新。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, replace
from typing import Any, Sequence

from .cli_help import wrap_lines
from .cli_input import PanelTab
from .utils import truncate_with_ellipsis

__all__ = [
    "DETAIL_HINT",
    "LIST_HINT",
    "NO_OUTPUT",
    "NO_TASKS",
    "OUTPUT_LINE_LIMIT",
    "TASKS_TITLE",
    "BackgroundTask",
    "command_first_line",
    "count_line",
    "detail_lines",
    "format_duration",
    "session_owner_id",
    "task_rows",
    "tasks_panel",
]


TASKS_TITLE = "Background"
NO_TASKS = "No tasks currently running"
NO_OUTPUT = "No output yet"
OUTPUT_LINE_LIMIT = 20
LIST_HINT = "↑/↓ to navigate · x to stop · enter to view · esc to close"
DETAIL_HINT = "← to go back · x to stop · enter/space to close · esc to close"

# 读输出时每次取的字节数：只取尾部，避免把大缓冲整体搬进内存。
_PEEK_CHUNK_BYTES = 64 * 1024

# 控制序列与控制字符：后台命令的输出直接进面板，显示前先剥掉。
_TERMINAL_SEQUENCE = re.compile(
    r"(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c|$)"
    r"|(?:\x1b[PX^_]|[\x90\x98\x9e\x9f])[^\x1b\x9c]*(?:\x1b\\|\x9c|$)"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*(?:[@-~]|$)"
    r"|\x1b[ -/]*[@-~]"
)
_CONTROL_CHARACTER = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]|\r")


@dataclass(frozen=True)
class BackgroundTask:
    """面板里的一个后台 shell；字段取自 BackgroundShellManager。"""

    bash_id: str
    command: str
    status: str
    elapsed_seconds: float
    output: tuple[str, ...] = ()


def _sanitize(text: str) -> str:
    """剥掉控制序列与控制字符，只留可显示的文本。"""

    return _CONTROL_CHARACTER.sub("", _TERMINAL_SEQUENCE.sub("", text.replace("\r\n", "\n")))


def session_owner_id(controller: Any) -> str | None:
    """本会话 Bash 工具用的 owner_id：CLI 为 None，ACP 为会话标识。"""

    tools = getattr(controller.session.agent, "tools", {}) or {}
    bash_tool = tools.get("bash")
    return getattr(bash_tool, "process_owner_id", None)


def _elapsed_seconds(shell: Any, now: float, offset: float) -> float:
    """运行时长。shell 的 start_time 是墙钟而 completed_at 是单调钟，按当前偏移换算。"""

    end = now
    if shell.status != "running" and shell.completed_at is not None:
        end = shell.completed_at + offset
    return max(0.0, end - shell.start_time)


def format_duration(seconds: float) -> str:
    """运行时长文本：秒、分钟或小时。"""

    total = int(max(0.0, seconds))
    if total < 60:
        return f"{total}s"
    minutes, rest = divmod(total, 60)
    if minutes < 60:
        return f"{minutes}m {rest}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m"


def command_first_line(command: str) -> str:
    """命令首行：列表项用它代表一个后台任务。"""

    for line in command.splitlines():
        text = _sanitize(line).strip()
        if text:
            return text
    return ""


def _peek_output(shell: Any, limit: int) -> list[str]:
    """读未消费的输出且不动缓冲区：模型用 bash_output 读到的仍是同一批行。"""

    buffer = getattr(shell, "_output", None)
    stream = getattr(buffer, "_stream", None)
    readable = int(getattr(buffer, "_readable", 0) or 0)
    if stream is None or readable <= 0:
        return []
    position = readable
    data = b""
    while position > 0 and data.count(b"\n") <= limit:
        size = min(_PEEK_CHUNK_BYTES, position)
        position -= size
        stream.seek(position)
        data = stream.read(size) + data
    lines = data.decode("utf-8", errors="replace").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if position > 0 and lines:
        # 缓冲区开头是被截断的一行，不完整。
        lines.pop(0)
    return [_sanitize(line) for line in lines[-limit:]]


def collect_tasks(controller: Any) -> list[BackgroundTask]:
    """列出本会话的后台 shell；只读管理器，不改变进程状态。"""

    from .tools.bash_tool import BackgroundShellManager

    owner = session_owner_id(controller)
    now = time.time()
    offset = now - time.monotonic()
    tasks: list[BackgroundTask] = []
    for bash_id in BackgroundShellManager.get_available_ids():
        shell = BackgroundShellManager.get(bash_id)
        if shell is None or shell.owner_id != owner:
            continue
        tasks.append(BackgroundTask(
            bash_id=shell.bash_id,
            command=_sanitize(shell.command),
            status=shell.status,
            elapsed_seconds=_elapsed_seconds(shell, now, offset),
            output=tuple(_peek_output(shell, OUTPUT_LINE_LIMIT)),
        ))
    return tasks


def count_line(count: int) -> str:
    """列表标题下的计数行：一个用 shell，其余用 shells。"""

    return f"{count} shell" if count == 1 else f"{count} shells"


def task_rows(tasks: Sequence[BackgroundTask]) -> list[tuple[str, str]]:
    """列表项 `● <命令首行>   <状态>`。"""

    return [
        (task.bash_id,
         f"● {command_first_line(task.command)}   {task.status}")
        for task in tasks
    ]


def detail_lines(task: BackgroundTask, *, notice: str | None = None,
                 width: int = 76) -> list[str]:
    """详情：状态、运行时长、命令与最近 20 行输出。"""

    lines: list[str] = []
    if notice:
        lines.append(notice)
    for field in (f"Status:   {task.status}",
                  f"Runtime:  {format_duration(task.elapsed_seconds)}",
                  f"Command:  {task.command}"):
        lines.extend(wrap_lines(field, width))
    lines.append("")
    lines.append("Output")
    if task.output:
        for line in task.output:
            lines.extend(wrap_lines(line, width))
    else:
        lines.append(NO_OUTPUT)
    return lines


def _panel_width(terminal: Any) -> int:
    columns = getattr(terminal, "columns", None)
    if callable(columns):
        return max(10, columns() - 4)
    return 76


def _detail_title(task: BackgroundTask, width: int) -> str:
    """详情页标题：命令首行。"""

    return truncate_with_ellipsis(command_first_line(task.command) or "(no command)", width)


async def tasks_panel(controller: Any) -> None:
    """打开 `/tasks` 后台任务面板：列表 → 详情；详情页的 ← 回到列表，Enter、Space 与 Esc 关闭面板。"""

    terminal = controller.terminal
    width = _panel_width(terminal)
    while True:
        tasks = collect_tasks(controller)
        if not tasks:
            await terminal.show_panel(TASKS_TITLE, [PanelTab(TASKS_TITLE, lines=[NO_TASKS])])
            return
        rows = task_rows(tasks)
        tab = PanelTab("Tasks", values=rows, groups={rows[0][0]: count_line(len(tasks))})
        result = await terminal.show_panel(TASKS_TITLE, [tab], hint=LIST_HINT,
                                          extra_keys=("x",))
        if result is None:
            return
        selected = result[1]
        key = getattr(terminal, "last_panel_key", None)
        task = next((item for item in tasks if item.bash_id == selected), None)
        if task is None:
            continue
        if key == "x":
            notice, _ = await _stop_task(controller, task)
            if notice is not None and notice.startswith("Error"):
                await terminal.show_panel(
                    TASKS_TITLE, [PanelTab(TASKS_TITLE, lines=[notice])])
            continue
        if not await _open_task(controller, task, width):
            return


async def _open_task(controller: Any, task: BackgroundTask, width: int) -> bool:
    """任务详情：列状态、运行时长、命令与输出。

    `←` 回到列表并返回 True；Enter、Space 与 Esc 关闭面板并返回 False。
    """

    terminal = controller.terminal
    notice: str | None = None
    while True:
        tabs = [PanelTab("Details", lines=detail_lines(task, notice=notice, width=width))]
        result = await terminal.show_panel(_detail_title(task, width), tabs, hint=DETAIL_HINT,
                                          extra_keys=("left", "x"), close_on_enter=True)
        if result is None:
            return False
        key = getattr(terminal, "last_panel_key", None)
        notice = None
        if key == "left":
            return True
        if key == "x":
            notice, task = await _stop_task(controller, task)
            continue
        return False


async def _stop_task(controller: Any, task: BackgroundTask) -> tuple[str | None, BackgroundTask]:
    """停止运行中的后台任务：走 BackgroundShellManager.terminate，失败时给出一行原因。"""

    from .tools.bash_tool import BackgroundShellManager

    if task.status != "running":
        return None, task
    try:
        await BackgroundShellManager.terminate(task.bash_id, session_owner_id(controller))
    except (ValueError, OSError) as error:
        return f"Error: {error}", task
    return "Stopped", replace(task, status="terminated")
