"""自定义状态行：执行用户设置 statusLine 的命令并维护显示内容。

规格：ui.md §5.6、interfaces.md §20、data-model.md §3.1、decisions.md D84。
命令只从用户层 settings.json 读取并执行；项目层、本机层与旧用户文件的同名键保留但不执行。
"""

from __future__ import annotations

import asyncio
import json
import os
import platform
import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .settings_store import read_settings_file, settings_path

__all__ = [
    "DEBOUNCE_SECONDS",
    "TIMEOUT_SECONDS",
    "StatusLineConfig",
    "StatusLineRunner",
    "build_status_line_payload",
    "clean_status_line_output",
    "install_permission_mode_trigger",
    "load_status_line_config",
    "save_status_line",
]

# 300ms 内的多次触发合并为一次执行；命令超过 10 秒视为超时并清空状态行。
DEBOUNCE_SECONDS = 0.3
TIMEOUT_SECONDS = 10.0
OUTPUT_LIMIT = 64 * 1024

# 只保留 SGR（颜色与字形）序列；其余转义序列与控制字符会移动光标、清屏或直写终端，一律删除。
# prompt_toolkit 会把 \x01…\x02 之间的内容原样写到终端，这两个字节同样删除。
_CONTROL_PATTERN = re.compile(
    r"(?P<sgr>\x1b\[[0-9;]*m)"
    r"|(?:\x1b\]|\x9d)[^\x07\x1b\x9c\n]*(?:\x07|\x1b\\|\x9c)?"  # OSC
    r"|(?:\x1b[P_^X]|[\x90\x98\x9e\x9f])[^\x1b\x9c\n]*(?:\x1b\\|\x9c)?"  # DCS/SOS/PM/APC
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]?"  # 其他 CSI
    r"|\x1b[ -/]*[0-~]?"
    r"|[\x00-\x08\x0b-\x1f\x7f-\x9f]"
)


@dataclass(frozen=True)
class StatusLineConfig:
    """用户设置里的 statusLine 配置。"""

    command: str
    padding: int = 0


def load_status_line_config(
    workspace: str | Path, *, home: Path | None = None
) -> StatusLineConfig | None:
    """读取用户层 settings.json 的 statusLine；未配置时返回 None。"""

    path = settings_path(workspace, scope="user", home=home)
    values = read_settings_file(path)
    if "statusLine" not in values:
        return None
    return _parse_config(values["statusLine"], path)


def _parse_config(value: Any, path: Path) -> StatusLineConfig:
    """按 data-model.md §3.1 校验 statusLine；非法值按设置文件错误方式抛出。"""

    if not isinstance(value, dict):
        raise ValueError(f"Invalid statusLine setting: {path} must be a JSON object")
    if value.get("type") != "command":
        raise ValueError(f"Invalid statusLine setting: {path} type must be 'command'")
    command = value.get("command")
    if not isinstance(command, str) or not command.strip():
        raise ValueError(f"Invalid statusLine setting: {path} command must be a non-empty string")
    padding = value.get("padding", 0)
    if isinstance(padding, bool) or not isinstance(padding, int) or padding < 0:
        raise ValueError(
            f"Invalid statusLine setting: {path} padding must be a non-negative integer"
        )
    return StatusLineConfig(command=command, padding=padding)


def save_status_line(workspace: str | Path, command: str | None, padding: int,
                     *, previous: StatusLineConfig | None) -> None:
    """只改用户层，不执行命令，不把项目提供的任何命令提升为用户授权。"""
    from .settings_store import SettingsConflictError, update_settings

    path = settings_path(workspace)

    def update(values: dict) -> dict:
        old = _parse_config(values["statusLine"], path) if "statusLine" in values else None
        if old != previous:
            raise SettingsConflictError("状态行已被修改，请重新打开设置")
        if command is None:
            values.pop("statusLine", None)
        else:
            new = {**values.get("statusLine", {}), "type": "command", "command": command, "padding": padding}
            _parse_config(new, path)
            values["statusLine"] = new
        return values

    update_settings(update, workspace=workspace)


def build_status_line_payload(
    *,
    session_id: str,
    workspace: str | Path,
    model: str,
    effort: str | None = None,
    context: Mapping[str, Any] | None = None,
    project_dir: str | Path | None = None,
    added_dirs: Sequence[str | Path] = (),
) -> dict[str, Any]:
    """按 interfaces.md §20 构造状态行命令的 stdin JSON。"""

    from . import __version__

    workspace_path = Path(workspace).resolve()
    size, used, remaining = _context_window(context)
    payload: dict[str, Any] = {
        "session_id": session_id,
        "cwd": str(workspace_path),
        "version": __version__,
        "model": {"id": model, "display_name": model},
        "workspace": {
            "current_dir": str(workspace_path),
            "project_dir": str(Path(project_dir).resolve()) if project_dir else str(workspace_path),
            "added_dirs": [str(Path(item).resolve()) for item in added_dirs],
        },
        "context_window": {
            "context_window_size": size,
            "used_percentage": used,
            "remaining_percentage": remaining,
        },
    }
    # interfaces.md §20：模型默认时省略 effort；default 是哨兵值，不是具体档位。
    level = (effort or "").strip()
    if level and level != "default":
        payload["effort"] = {"level": level}
    return payload


def _context_window(
    context: Mapping[str, Any] | None,
) -> tuple[int | None, float | None, float | None]:
    """从上下文状态取窗口大小与占比；没有估算时两个占比为 None。"""

    if not context:
        return None, None, None
    size = context.get("context_window") or context.get("input_limit")
    estimated = context.get("estimated_tokens")
    if not size or estimated is None:
        return (int(size) if size else None), None, None
    used = round(float(estimated) / float(size) * 100, 1)
    return int(size), used, round(100.0 - used, 1)


def _shell_arguments(
    command: str, workspace: Path, size: tuple[int, int] | None = None
) -> tuple[list[str], dict[str, str]]:
    """按仓库既有的 shell 定位选择执行器：Windows 优先 Git Bash，否则 PowerShell。"""

    from .tools.bash_tool import _ShellProcessRunner

    runner = _ShellProcessRunner()
    runner._init_shell_process(str(workspace), None, None, None)
    environment = dict(runner._subprocess_env or os.environ)
    if size is not None:
        environment["COLUMNS"], environment["LINES"] = str(size[0]), str(size[1])
    if runner.is_windows:
        if runner._bundled_win_bash is not None:
            environment["PATH"] = _prepend_path(
                environment.get("PATH"), runner._bundled_win_path_dirs
            )
            return [str(runner._bundled_win_bash), "-c", command], environment
        script = (
            "[Console]::InputEncoding = [Console]::OutputEncoding = "
            "[System.Text.UTF8Encoding]::new($false)\n"
            f"{command}\nexit $LASTEXITCODE"
        )
        return [str(runner._powershell_executable), "-NoProfile", "-Command", script], environment
    return [str(runner._login_shell), "-c", command], environment


def _prepend_path(existing: str | None, directories: Sequence[str]) -> str:
    parts = [item for item in directories if item]
    if existing:
        parts.append(existing)
    return os.pathsep.join(parts)


async def _spawn(
    command: str, workspace: Path, size: tuple[int, int] | None = None
) -> asyncio.subprocess.Process:
    """在会话工作区启动状态行命令，stdin 传入 JSON 文档。"""

    arguments, environment = _shell_arguments(command, workspace, size)
    options = dict(
        cwd=str(workspace),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=environment,
    )
    if platform.system() == "Windows":
        from .tools.bash_windows_job import create_owned_windows_subprocess

        return await create_owned_windows_subprocess(
            *arguments, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **options
        )
    return await asyncio.create_subprocess_exec(*arguments, start_new_session=True, **options)


async def _settle(task: asyncio.Task) -> None:
    """即使调用方被取消也要完成清理。"""

    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue


async def _reap(launch: asyncio.Task) -> None:
    """等启动完成后结束整棵进程树：命令已正常退出时也要收掉后台子进程与 Job 句柄。"""

    from .tools.bash_tool import BashTool

    await asyncio.wait([launch])
    if launch.exception() is not None:
        return
    process = launch.result()
    try:
        await BashTool._terminate_process_tree(process)
    except TimeoutError:
        # Windows 上确认退出超过时限：Job 句柄已关闭，进程树仍会结束；本次显示结果照常更新。
        pass
    try:
        await asyncio.wait_for(process.wait(), timeout=2)
    except (asyncio.TimeoutError, OSError):
        pass


async def _exchange(process: asyncio.subprocess.Process, wire: bytes) -> bytes:
    """写入 stdin 并等命令退出，返回不超过上限的 stdout；超出部分读出后丢弃。"""

    output = bytearray()

    async def feed() -> None:
        try:
            process.stdin.write(wire)
            await process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            process.stdin.close()

    async def drain(stream: asyncio.StreamReader, sink: bytearray | None) -> None:
        while chunk := await stream.read(8192):
            if sink is not None:
                sink.extend(chunk[: OUTPUT_LIMIT - len(sink)])

    await asyncio.gather(
        feed(), drain(process.stdout, output), drain(process.stderr, None), process.wait()
    )
    return bytes(output)


def clean_status_line_output(text: str) -> list[str]:
    """把命令输出整理成显示行：保留颜色序列，删除其余控制内容。"""

    def keep(match: re.Match[str]) -> str:
        sequence = match.group("sgr")
        # 超过 255 的颜色分量会生成非法样式串，使渲染抛错。
        if sequence and all(int(item or 0) <= 255 for item in sequence[2:-1].split(";")):
            return sequence
        return ""

    text = _CONTROL_PATTERN.sub(keep, text.replace("\r\n", "\n"))
    return [line.expandtabs() for line in text.split("\n")]


class StatusLineRunner:
    """按 ui.md §5.6 运行状态行命令：合并触发、取消旧命令、超时与非 0 清空。"""

    def __init__(
        self,
        config: StatusLineConfig,
        *,
        workspace: str | Path,
        payload: Callable[[], dict[str, Any]],
        on_update: Callable[[], None] | None = None,
        size: Callable[[], tuple[int, int]] | None = None,
        debounce: float = DEBOUNCE_SECONDS,
        timeout: float = TIMEOUT_SECONDS,
    ) -> None:
        self.config = config
        self._workspace = Path(workspace)
        self._payload = payload
        self._on_update = on_update
        self._size = size
        self._debounce = debounce
        self._timeout = timeout
        self._lines: list[str] = []
        self._timer: asyncio.TimerHandle | None = None
        self._task: asyncio.Task | None = None
        # 被新触发取消的任务仍在回收进程，退出时要一并等完。
        self._tasks: set[asyncio.Task] = set()
        self._generation = 0

    @property
    def padding(self) -> int:
        """状态行左侧缩进列数。"""

        return self.config.padding

    @property
    def lines(self) -> list[str]:
        """当前状态行内容；命令没有产出内容时为空。"""

        return list(self._lines)

    def trigger(self) -> None:
        """请求刷新：合并窗口内的多次触发，新触发取消仍在运行的命令。"""

        self._generation += 1
        self._cancel_timer()
        self._cancel_task()
        self._timer = asyncio.get_running_loop().call_later(self._debounce, self._start)

    async def close(self) -> None:
        """退出会话时结束仍在运行的命令。"""

        self._cancel_timer()
        self._cancel_task()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _cancel_task(self) -> None:
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()

    def _start(self) -> None:
        self._timer = None
        self._task = asyncio.create_task(self._run(self._generation))
        self._tasks.add(self._task)
        self._task.add_done_callback(self._tasks.discard)

    def _apply(self, generation: int, lines: list[str]) -> None:
        """只有最新一次触发可以更新显示内容。"""

        if generation != self._generation:
            return
        self._lines = lines
        if self._on_update is not None:
            self._on_update()

    async def _run(self, generation: int) -> None:
        """执行一次状态行命令，按退出码与输出更新显示内容。"""

        wire = (
            json.dumps(self._payload(), ensure_ascii=False, allow_nan=False) + "\n"
        ).encode("utf-8")
        launch = asyncio.create_task(_spawn(
            self.config.command, self._workspace,
            self._size() if self._size is not None else None,
        ))
        lines: list[str] = []
        try:
            # 取消时进程可能已经创建但句柄尚未返回，启动任务不能随之取消。
            process = await asyncio.shield(launch)
            output = await asyncio.wait_for(_exchange(process, wire), timeout=self._timeout)
            if process.returncode == 0:
                lines = clean_status_line_output(output.decode("utf-8", errors="replace").rstrip("\r\n"))
        except (OSError, asyncio.TimeoutError):
            pass
        finally:
            await _settle(asyncio.create_task(_reap(launch)))
        self._apply(generation, lines if any(line.strip() for line in lines) else [])


def install_permission_mode_trigger(controller: Any, runner: StatusLineRunner) -> None:
    """权限模式切换后刷新状态行：斜杠命令、Shift+Tab 与切换主 Agent 都经由 apply_setting。"""

    original = controller.apply_setting

    async def apply_setting(key: str, value: Any, *, activation: Any = None) -> None:
        before = controller.settings.permission_mode
        await original(key, value, activation=activation)
        if controller.settings.permission_mode != before:
            runner.trigger()

    controller.apply_setting = apply_setting
