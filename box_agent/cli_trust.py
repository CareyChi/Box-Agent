"""首次信任对话与目录信任记录（U23a，ui.md §5.7、data-model.md §3.6）。

信任的键是工作区所在 Git 仓库根，不在仓库中时为工作区目录；子目录继承。
记录写在 `<home>/trusted-folders.json`，用户主目录不写入。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .settings_store import read_settings_file, write_json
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
    folders = _load_folders(path)
    entry = str(key)
    if any(_resolved(folder) == key for folder in folders):
        return
    folders.append(entry)
    write_json(path, {"version": TRUST_VERSION, "folders": folders})


async def trust_dialog(terminal: Any, workspace: str | Path) -> bool:
    """显示首次信任对话；选择 `No, exit` 与 Esc 一致，都视为否。

    对话标题为 `Accessing workspace:`，正文按 ui.md §5.7 的顺序给出：工作区路径、安全检查问题与能力说明。
    """

    description = [
        str(Path(workspace)),
        TRUST_SAFETY_CHECK,
        TRUST_EXPLANATION,
    ]
    selection = await terminal.choose(
        TRUST_TITLE, list(TRUST_OPTIONS), current=TRUST_NO, description=description,
        hint=TRUST_KEY_HINT, escape_result=TRUST_NO,
    )
    return selection == TRUST_YES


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
