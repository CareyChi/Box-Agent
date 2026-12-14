"""首次信任对话与目录信任记录（U23a、U26，ui.md §5.7、data-model.md §3.6）。

信任的键是工作区所在 Git 仓库根，不在仓库中时为工作区目录；子目录继承。
记录写在 `<home>/trusted-folders.json`，用户主目录不写入。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import Layout, Window

from box_agent.cli_input import _wrap_fragments
from box_agent.cli_screen import ClickControl, prepare_dialog

from .settings_store import _settings_lock, read_settings_file, write_json
from .user_paths import state_path

__all__ = [
    "TRUST_EXPLANATION",
    "TRUST_FILE_NAME",
    "TRUST_KEY_HINT",
    "TRUST_NO",
    "TRUST_OPTIONS",
    "TRUST_SAFETY_CHECK",
    "TRUST_TITLE",
    "TRUST_VERSION",
    "TRUST_YES",
    "clear_session_trust",
    "is_trusted",
    "record_trust",
    "trust_dialog",
    "trust_dialog_fragments",
    "trust_key",
    "trusted_folders_path",
]

TRUST_FILE_NAME = "trusted-folders.json"
TRUST_VERSION = 1

# 用户主目录的接受不写入信任文件，只在本进程内有效（data-model.md §3.6）。
_SESSION_TRUSTED: set[Path] = set()

TRUST_TITLE = "Accessing workspace:"
TRUST_SAFETY_CHECK = (
    "Quick safety check: Is this a project you created or one you trust? "
    "(Like your own code, a well-known open source project, or work from your team). "
    "If not, take a moment to review what's in this folder first."
)
TRUST_EXPLANATION = "Box Agent'll be able to read, edit, and execute files here."
TRUST_KEY_HINT = "enter to confirm · esc to cancel"
TRUST_YES = "yes"
TRUST_NO = "no"
# 选项顺序与初始选中项按 ui.md §5.7："No, exit" 在前并初始选中，Esc 等同于它。
TRUST_OPTIONS = ((TRUST_NO, "No, exit"), (TRUST_YES, "Yes, I trust this folder"))


def trusted_folders_path(home: Path | None = None) -> Path:
    """返回信任记录文件路径；`home` 为空时取 Box-Agent 用户目录。"""

    if home is None:
        return state_path(TRUST_FILE_NAME)
    return Path(home) / TRUST_FILE_NAME


def trust_key(workspace: str | Path) -> Path:
    """返回信任键：工作区所在的 Git 仓库根，不在仓库中时为工作区目录。"""

    directory = Path(workspace).expanduser().resolve()
    for candidate in (directory, *directory.parents):
        if (candidate / ".git").exists():
            return candidate
    return directory


def is_trusted(home: Path | None, workspace: str | Path) -> bool:
    """判断工作区是否已信任；已信任目录下的子目录继承信任。

    用户主目录的接受只在本进程内有效，由本模块记录，不读信任文件。
    """

    key = trust_key(workspace)
    if key in _SESSION_TRUSTED or any(parent in _SESSION_TRUSTED for parent in key.parents):
        return True
    path = trusted_folders_path(home)
    # 初次询问前不产生锁文件；若首个写入者已持锁，则等待发布后再判断。
    if not path.exists() and not path.with_name(path.name + ".lock").exists():
        return False
    with _settings_lock(path):
        folders = _load_folders(path)
    if not folders:
        return False
    trusted = {_resolved(folder) for folder in folders}
    if key in trusted:
        return True
    return any(parent in trusted for parent in key.parents)


def clear_session_trust() -> None:
    """清空本进程内已接受但未落盘的信任键，供测试隔离。"""

    _SESSION_TRUSTED.clear()


def record_trust(home: Path | None, workspace: str | Path) -> None:
    """把工作区记入信任列表；用户主目录只对本次会话有效，不写入文件。"""

    key = trust_key(workspace)
    if key == _user_home():
        # 用户主目录不写入信任文件，本次进程内的接受即信任。
        _SESSION_TRUSTED.add(key)
        return
    path = trusted_folders_path(home)
    with _settings_lock(path):
        folders = _load_folders(path)
        if any(_resolved(folder) == key for folder in folders):
            return
        folders.append(str(key))
        write_json(path, {"version": TRUST_VERSION, "folders": folders})


def trust_dialog_fragments(
    workspace: str, selection: int, width: int
) -> list[tuple[str, str]]:
    """按 ui.md §5.7 构造信任对话：一条占满宽度的横线，其下内容缩进一格、无外框、段落之间空一行。

    选项不编号，选中项以 `❯ ` 为前缀；末行为按键提示。
    """

    result: list[tuple[str, str]] = [("class:promptborder", "─" * max(0, width)), ("", "\n")]
    body_width = max(1, width - 1)
    for index, paragraph in enumerate((TRUST_TITLE, workspace, TRUST_SAFETY_CHECK, TRUST_EXPLANATION)):
        if index:
            result.append(("", "\n\n"))
        for line_index, line in enumerate(_wrap_fragments([("class:text", paragraph)], body_width)):
            if line_index:
                result.append(("", "\n"))
            result.append(("", " "))
            result.extend(line)
    result.append(("", "\n\n"))
    for index, (_, label) in enumerate(TRUST_OPTIONS):
        if index:
            result.append(("", "\n"))
        result.append(("", " "))
        result.append(("class:suggestion" if index == selection else "class:text",
                       f"❯ {label}" if index == selection else f"  {label}"))
    result.append(("", "\n\n"))
    result.append(("", " "))
    result.append(("class:inactive", TRUST_KEY_HINT))
    return result


async def trust_dialog(terminal: Any, workspace: str | Path) -> bool:
    """显示首次信任对话；选择 `No, exit` 与 Esc 一致，都视为否。

    版式按 ui.md §5.7 自行渲染，不走通用选择器的边框；对话期间由 `terminal.pause()`
    让出 stdin，与主输入提示共用同一份输入源。
    """

    path = str(Path(workspace))
    selection = 0
    async with terminal.pause():
        def fragments():
            return trust_dialog_fragments(path, selection, terminal.session.output.get_size().columns)

        def click(row, _column):
            # 按键提示前一行留空，其上是两行选项。
            row_count = sum(text.count("\n") for _, text in fragments()) + 1
            index = row - (row_count - len(TRUST_OPTIONS) - 2)
            if 0 <= index < len(TRUST_OPTIONS):
                get_app().exit(result=TRUST_OPTIONS[index][0])

        control = ClickControl(fragments, click, focusable=True)
        bindings = KeyBindings()

        @bindings.add("up")
        @bindings.add("c-p")
        def previous(event) -> None:
            nonlocal selection
            selection = (selection - 1) % len(TRUST_OPTIONS)
            event.app.invalidate()

        @bindings.add("down")
        @bindings.add("c-n")
        @bindings.add("tab")
        def next_choice(event) -> None:
            nonlocal selection
            selection = (selection + 1) % len(TRUST_OPTIONS)
            event.app.invalidate()

        @bindings.add("enter")
        def accept(event) -> None:
            event.app.exit(result=TRUST_OPTIONS[selection][0])

        @bindings.add("escape")
        @bindings.add("c-c")
        def cancel(event) -> None:
            event.app.exit(result=TRUST_NO)

        window = Window(control, dont_extend_height=True, wrap_lines=False)
        dialog = Application(
            layout=Layout(window, focused_element=control),
            key_bindings=bindings,
            style=terminal.session.style,
            erase_when_done=True,
            input=terminal.session.input,
            output=terminal.session.output,
        )
        prepare_dialog(dialog)
        return await dialog.run_async() == TRUST_YES


def _user_home() -> Path:
    return Path.home().resolve()


def _resolved(path: str | Path) -> Path:
    """把记录里的路径还原成可比较的绝对路径。"""

    return Path(path).expanduser().resolve()


def _load_folders(path: Path) -> list[str]:
    """读取信任列表；文件不存在时为空，内容非法时报错。"""

    if not path.exists():
        return []
    document = read_settings_file(path)
    version = document.get("version")
    if version != TRUST_VERSION:
        raise ValueError(f"Unsupported trusted folders version: {version!r} ({path})")
    folders = document.get("folders")
    if not isinstance(folders, list) or not all(isinstance(item, str) for item in folders):
        raise ValueError(f"Invalid trusted folders file: {path}")
    return list(folders)
