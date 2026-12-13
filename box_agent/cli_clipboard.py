"""剪贴板图片读取与粘贴占位（U22a，ui.md §5.7）。

read_clipboard_image 用 Pillow 的 ImageGrab 取剪贴板图片并统一转成 PNG 字节：
剪贴板是图片文件路径列表时取其中的图片文件；Linux 缺少 wl-paste 或 xclip 时
抛 ClipboardUnavailable；剪贴板没有图片时返回 None。读取与转换的具体失败
（OSError、子进程错误、解码与转换错误）也按 ClipboardUnavailable 抛出，
由调用方显示给用户。

PastedImages 记录本次会话粘贴的图片，在输入框插入 "[Image #N]" 占位；
blocks_for 按文本中仍存在的占位给出图片块，删除占位即移除对应图片。

PastedText 是随文本搬运的粘贴图片：草稿交接与排队消息取回都靠它把图片
带过终端边界，图片块按文本中占位的出现顺序排列。
"""

from __future__ import annotations

import base64
import io
import re
import shutil
import subprocess
import sys
from typing import Any, Iterable

from PIL import Image, ImageGrab, UnidentifiedImageError


__all__ = [
    "ClipboardUnavailable",
    "MAX_IMAGES",
    "PastedImages",
    "PastedText",
    "read_clipboard_image",
]


MAX_IMAGES = 20

_PLACEHOLDER = re.compile(r"\[Image #(\d+)\]")


class ClipboardUnavailable(RuntimeError):
    """当前系统无法读取剪贴板图片。"""


def read_clipboard_image() -> bytes | None:
    """读取剪贴板图片并返回 PNG 字节；剪贴板没有图片时返回 None。"""

    if _system_name() == "linux" and not (shutil.which("wl-paste") or shutil.which("xclip")):
        raise ClipboardUnavailable("Reading clipboard images on Linux requires wl-paste or xclip")
    try:
        grabbed = ImageGrab.grabclipboard()
    except NotImplementedError as error:
        raise ClipboardUnavailable(str(error)) from error
    except (OSError, subprocess.SubprocessError, Image.DecompressionBombError) as error:
        raise ClipboardUnavailable(f"Failed to read the clipboard image: {error}") from error
    if grabbed is None:
        return None
    if isinstance(grabbed, list):
        return _png_from_paths(grabbed)
    try:
        return _png_bytes(grabbed)
    except (OSError, ValueError) as error:
        raise ClipboardUnavailable(f"Failed to convert the clipboard image: {error}") from error


def _system_name() -> str:
    """当前系统：windows、macos 或 linux。"""

    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def _png_from_paths(paths: list[str]) -> bytes | None:
    """剪贴板是图片文件路径列表时，取其中第一个可读的图片文件。"""

    for path in paths:
        try:
            with Image.open(path) as opened:
                opened.load()
                return _png_bytes(opened)
        except UnidentifiedImageError:
            continue
        except (OSError, ValueError, Image.DecompressionBombError) as error:
            raise ClipboardUnavailable(f"Failed to read the clipboard image: {error}") from error
    return None


def _png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class PastedImages:
    """本次会话粘贴的图片，与输入框中的占位对应。"""

    def __init__(self) -> None:
        self._images: dict[int, bytes] = {}
        self._counter = 0

    def add(self, png: bytes) -> str:
        """保存图片并返回占位文本 "[Image #N]"，编号在会话内递增。"""

        self._counter += 1
        self._images[self._counter] = png
        return f"[Image #{self._counter}]"

    def add_at(self, number: int, png: bytes) -> None:
        """按指定编号保存图片：草稿与排队消息交接时编号保持一致。"""

        self._images[number] = png
        self._counter = max(self._counter, number)

    def blocks_for(self, text: str) -> list[dict[str, Any]]:
        """按文本中仍存在的占位给出图片块；图片超过 20 张时抛 ValueError。"""

        blocks = self.image_blocks(text)
        if len(blocks) > MAX_IMAGES:
            raise ValueError(f"Too many pasted images (max {MAX_IMAGES})")
        return blocks

    def image_blocks(self, text: str) -> list[dict[str, Any]]:
        """按文本中仍存在的占位给出图片块，不做数量上限检查。"""

        return [
            {"type": "image",
             "data": base64.b64encode(self._images[number]).decode("ascii"),
             "mimeType": "image/png"}
            for number in self.present_numbers(text)
            if number in self._images
        ]

    def restore(self, text: str, blocks: Iterable[dict[str, Any]]) -> None:
        """把随文本搬运的图片块放回图片表，编号按文本中占位的顺序对应。"""

        images = [block for block in blocks if block.get("type") == "image"]
        for number, block in zip(self.present_numbers(text), images):
            self.add_at(number, base64.b64decode(block["data"]))

    def clear(self) -> None:
        """丢弃已保存的图片；编号在会话内继续递增。"""

        self._images.clear()

    def present_numbers(self, text: str) -> list[int]:
        """文本中仍存在的占位编号，按出现顺序，不重复。"""

        numbers: list[int] = []
        for match in _PLACEHOLDER.finditer(text):
            number = int(match.group(1))
            if number not in numbers:
                numbers.append(number)
        return numbers


class PastedText(str):
    """随文本搬运的粘贴图片。

    图片块按文本中占位的出现顺序排列，与 cli.py 排队的输入文本同形：
    草稿交接（take_draft / restore_draft）与排队消息取回都靠它把图片
    带过终端边界，占位编号保持一致。
    """

    images: tuple[dict[str, Any], ...]

    def __new__(cls, text: str, images: Iterable[dict[str, Any]] = ()) -> "PastedText":
        value = super().__new__(cls, text)
        value.images = tuple(images)
        return value

    def __getnewargs__(self) -> tuple[str, tuple[dict[str, Any], ...]]:
        # 深拷贝与 pickle 按 str 子类的构造参数重建；不带参数会丢失图片块。
        return str(self), self.images
