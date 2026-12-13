"""外部编辑器（U22a，ui.md §5.7）。

编辑器命令按 VISUAL → EDITOR 选取：两者都未设置时 Windows 用记事本，其他系统用 vi。
edit_text 把文本写入临时文件、在事件循环外启动编辑器、读回内容并删除临时文件；
写入与读回都不做换行翻译，临时文件与原文的行尾一致；
编辑器非 0 退出或无法启动时抛 EditorError。终端挂起由调用方处理。
"""

from __future__ import annotations

import asyncio
import os
import shlex
import subprocess
import tempfile
from pathlib import Path
from typing import Mapping


__all__ = ["EditorError", "edit_text", "editor_command"]


WINDOWS_PLATFORMS = {"nt", "win32", "windows"}


class EditorError(RuntimeError):
    """编辑器无法启动，或以非 0 退出。"""


def editor_command(*, environment: Mapping[str, str] | None = None,
                   platform: str | None = None) -> list[str]:
    """编辑器命令行：VISUAL 优先，其次 EDITOR，都没有时 Windows 用记事本、其他系统用 vi。

    environment 默认取 os.environ；platform 默认取 os.name，
    "nt"、"win32"、"windows" 视为 Windows（大小写不敏感）。
    """

    env = os.environ if environment is None else environment
    value = _editor_value(env)
    windows = _is_windows(os.name if platform is None else platform)
    if value.strip():
        return _split_command(value, windows=windows)
    return ["notepad"] if windows else ["vi"]


def _editor_value(environment: Mapping[str, str]) -> str:
    """VISUAL 优先，其次 EDITOR；空值与纯空白都算未设置。"""

    for name in ("VISUAL", "EDITOR"):
        value = environment.get(name)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _is_windows(platform: str) -> bool:
    return platform.strip().lower() in WINDOWS_PLATFORMS


def _split_command(value: str, *, windows: bool) -> list[str]:
    """拆分编辑器命令行；Windows 保留路径里的反斜杠，引号内的空格不拆分。"""

    if not windows:
        return shlex.split(value)
    return _split_windows(value)


def _split_windows(value: str) -> list[str]:
    """Windows 命令行拆分：空白分隔，引号分组，反斜杠按原样保留。"""

    parts: list[str] = []
    current: list[str] = []
    quote: str | None = None
    quoted = False
    for char in value:
        if quote is not None:
            if char == quote:
                quote = None
            else:
                current.append(char)
            continue
        if char in "\"'":
            quote = char
            quoted = True
            continue
        if char.isspace():
            if current or quoted:
                parts.append("".join(current))
                current = []
                quoted = False
            continue
        current.append(char)
    if current or quoted:
        parts.append("".join(current))
    return parts


async def edit_text(text: str, *, suffix: str = ".md",
                    environment: Mapping[str, str] | None = None) -> str:
    """在外部编辑器中编辑文本，返回编辑器保存的内容（去掉末尾换行）。

    编辑器以 0 退出时返回文件内容；非 0 退出、无法启动、命令无法解析、
    保存的内容不是 UTF-8 文本或临时文件删不掉时抛 EditorError。
    临时文件用后删除。
    """

    handle, name = tempfile.mkstemp(suffix=suffix)
    path = Path(name)
    try:
        # 不做换行翻译：临时文件与原文的行尾一致，读回时也保持原样。
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
        try:
            command = [*editor_command(environment=environment), str(path)]
        except ValueError as error:
            raise EditorError(f"Invalid editor command: {error}") from error
        try:
            result = await asyncio.to_thread(subprocess.run, command, check=False)
        except OSError as error:
            raise EditorError(f"Editor failed to start: {error}") from error
        if result.returncode != 0:
            raise EditorError(f"Editor exited with code {result.returncode}")
        try:
            with open(path, encoding="utf-8", newline="") as stream:
                content = stream.read()
        except UnicodeDecodeError as error:
            raise EditorError(f"Editor saved a file that is not UTF-8 text: {error}") from error
    finally:
        try:
            path.unlink(missing_ok=True)
        except PermissionError as error:
            raise EditorError(f"Cannot remove the temporary file: {error}") from error
    return _strip_trailing_newline(content)


def _strip_trailing_newline(text: str) -> str:
    """去掉编辑器保存的末尾换行。"""

    if text.endswith("\r\n"):
        return text[:-2]
    if text.endswith("\n"):
        return text[:-1]
    return text
