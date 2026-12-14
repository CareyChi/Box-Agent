"""U22a：外部编辑器与剪贴板图片粘贴（ui.md §5.7）。"""

from __future__ import annotations

import asyncio
import base64
import io
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from box_agent import cli_clipboard, cli_editor
from box_agent.api.input import UserInput
from box_agent.cli_clipboard import ClipboardUnavailable, PastedImages, read_clipboard_image
from box_agent.cli_editor import EditorError, edit_text, editor_command


EDIT_SCRIPT = r"""
import sys
from pathlib import Path

Path(sys.argv[1]).write_text("edited body\n", encoding="utf-8")
"""

CJK_SCRIPT = r"""
import sys
from pathlib import Path

Path(sys.argv[1]).write_bytes("第一行\n第二行".encode("utf-8"))
"""

CRLF_SCRIPT = r"""
import sys
from pathlib import Path

Path(sys.argv[1]).write_bytes(b"first\r\nsecond")
"""

RECORD_SCRIPT = r"""
import os
import sys
from pathlib import Path

Path(sys.argv[1]).write_text("edited body\n", encoding="utf-8")
Path(os.environ["BOX_AGENT_EDITOR_RECORD"]).write_text(sys.argv[1], encoding="utf-8")
"""

BAD_ENCODING_SCRIPT = r"""
import sys
from pathlib import Path

Path(sys.argv[1]).write_bytes(b"\xff\xfe not utf-8")
"""

RECORD_AND_FAIL_SCRIPT = r"""
import os
import sys
from pathlib import Path

Path(os.environ["BOX_AGENT_EDITOR_RECORD"]).write_text(sys.argv[1], encoding="utf-8")
sys.exit(3)
"""

SLOW_SCRIPT = r"""
import sys
import time
from pathlib import Path

time.sleep(0.3)
Path(sys.argv[1]).write_text("edited body\n", encoding="utf-8")
"""


def write_script(tmp_path, body, name="editor.py"):
    script = tmp_path / name
    script.write_text(body, encoding="utf-8")
    return script


def editor_environment(script):
    return {"VISUAL": f'"{sys.executable}" "{script}"'}


def png_bytes(size=(2, 2), color=(10, 20, 30)):
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def test_editor_command_prefers_visual_over_editor():
    command = editor_command(environment={"VISUAL": "code --wait", "EDITOR": "vim"},
                              platform="linux")

    assert command == ["code", "--wait"]


def test_editor_command_falls_back_to_editor():
    assert editor_command(environment={"EDITOR": "vim -f"}, platform="linux") == ["vim", "-f"]


def test_editor_command_ignores_a_blank_visual_value():
    assert editor_command(environment={"VISUAL": "   ", "EDITOR": "nano"},
                           platform="linux") == ["nano"]


def test_editor_command_defaults_to_notepad_on_windows():
    assert editor_command(environment={}, platform="nt") == ["notepad"]
    assert editor_command(environment={}, platform="win32") == ["notepad"]


def test_editor_command_defaults_to_vi_on_other_systems():
    assert editor_command(environment={}, platform="linux") == ["vi"]
    assert editor_command(environment={}, platform="linux") == ["vi"]


def test_editor_command_splits_a_windows_path_with_spaces_and_arguments():
    value = '"C:\\Program Files\\Microsoft VS Code\\code.exe" --wait'

    command = editor_command(environment={"VISUAL": value}, platform="nt")

    assert command == ["C:\\Program Files\\Microsoft VS Code\\code.exe", "--wait"]


def test_editor_command_keeps_windows_backslashes():
    assert editor_command(environment={"VISUAL": r"C:\Tools\notepad++.exe"},
                           platform="nt") == [r"C:\Tools\notepad++.exe"]


def test_edit_text_returns_the_edited_content_without_the_trailing_newline(tmp_path):
    script = write_script(tmp_path, EDIT_SCRIPT)

    result = asyncio.run(edit_text("draft", environment=editor_environment(script)))

    assert result == "edited body"


def test_edit_text_keeps_multiline_content(tmp_path):
    script = write_script(tmp_path, CJK_SCRIPT)

    result = asyncio.run(edit_text("草稿", environment=editor_environment(script)))

    assert result == "第一行\n第二行"


def test_edit_text_keeps_the_line_endings_of_the_edited_file(tmp_path):
    """编辑器不做换行翻译：保存的 CRLF 原样返回。"""

    script = write_script(tmp_path, CRLF_SCRIPT)

    result = asyncio.run(edit_text("draft", environment=editor_environment(script)))

    assert result == "first\r\nsecond"


def test_edit_text_removes_the_temporary_file(tmp_path, monkeypatch):
    script = write_script(tmp_path, RECORD_SCRIPT)
    record = tmp_path / "target.txt"
    monkeypatch.setenv("BOX_AGENT_EDITOR_RECORD", str(record))

    asyncio.run(edit_text("draft", suffix=".txt", environment=editor_environment(script)))

    target = Path(record.read_text(encoding="utf-8"))
    assert target.suffix == ".txt"
    assert not target.exists()


def test_edit_text_reports_a_nonzero_editor_exit(tmp_path, monkeypatch):
    script = write_script(tmp_path, RECORD_AND_FAIL_SCRIPT)
    record = tmp_path / "target.txt"
    monkeypatch.setenv("BOX_AGENT_EDITOR_RECORD", str(record))

    with pytest.raises(EditorError) as error:
        asyncio.run(edit_text("draft", environment=editor_environment(script)))

    assert "3" in str(error.value)
    assert not Path(record.read_text(encoding="utf-8")).exists()


def test_edit_text_reports_an_editor_that_cannot_start():
    with pytest.raises(EditorError):
        asyncio.run(edit_text("draft", environment={"VISUAL": "box-agent-no-such-editor"}))


def test_edit_text_does_not_block_the_event_loop(tmp_path):
    script = write_script(tmp_path, SLOW_SCRIPT)
    ticks = 0

    async def scenario():
        nonlocal ticks

        async def ticker():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.01)
                ticks += 1

        task = asyncio.create_task(ticker())
        try:
            return await edit_text("draft", environment=editor_environment(script))
        finally:
            task.cancel()

    assert asyncio.run(scenario()) == "edited body"
    assert ticks > 0


def test_read_clipboard_image_returns_png_bytes(monkeypatch):
    monkeypatch.setattr(cli_clipboard, "_system_name", lambda: "windows")
    monkeypatch.setattr(cli_clipboard.ImageGrab, "grabclipboard",
                        lambda: Image.new("RGB", (3, 4), (1, 2, 3)))

    data = read_clipboard_image()

    assert data is not None
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    with Image.open(io.BytesIO(data)) as opened:
        assert opened.size == (3, 4)


def test_read_clipboard_image_reads_an_image_file_from_the_clipboard(monkeypatch, tmp_path):
    image_path = tmp_path / "shot.png"
    image_path.write_bytes(png_bytes())
    note_path = tmp_path / "note.txt"
    note_path.write_text("not an image", encoding="utf-8")
    monkeypatch.setattr(cli_clipboard, "_system_name", lambda: "windows")
    monkeypatch.setattr(cli_clipboard.ImageGrab, "grabclipboard",
                        lambda: [str(note_path), str(image_path)])

    data = read_clipboard_image()

    assert data is not None
    with Image.open(io.BytesIO(data)) as opened:
        assert opened.size == (2, 2)
        assert opened.convert("RGB").getpixel((0, 0)) == (10, 20, 30)


def test_read_clipboard_image_returns_none_without_an_image(monkeypatch):
    monkeypatch.setattr(cli_clipboard, "_system_name", lambda: "windows")
    monkeypatch.setattr(cli_clipboard.ImageGrab, "grabclipboard", lambda: None)

    assert read_clipboard_image() is None


def test_read_clipboard_image_uses_the_linux_tools_when_present(monkeypatch):
    monkeypatch.setattr(cli_clipboard, "_system_name", lambda: "linux")
    monkeypatch.setattr(cli_clipboard.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(cli_clipboard.ImageGrab, "grabclipboard",
                        lambda: Image.new("RGB", (2, 2)))

    assert read_clipboard_image() is not None


def test_read_clipboard_image_reports_a_missing_linux_tool(monkeypatch):
    monkeypatch.setattr(cli_clipboard, "_system_name", lambda: "linux")
    monkeypatch.setattr(cli_clipboard.shutil, "which", lambda name: None)

    def forbidden():
        raise AssertionError("工具缺失时不应读取剪贴板")

    monkeypatch.setattr(cli_clipboard.ImageGrab, "grabclipboard", forbidden)

    with pytest.raises(ClipboardUnavailable):
        read_clipboard_image()


def test_read_clipboard_image_reports_the_missing_tool_reported_by_pillow(monkeypatch):
    monkeypatch.setattr(cli_clipboard, "_system_name", lambda: "linux")
    monkeypatch.setattr(cli_clipboard.shutil, "which", lambda name: f"/usr/bin/{name}")

    def missing():
        raise NotImplementedError("wl-paste or xclip is required")

    monkeypatch.setattr(cli_clipboard.ImageGrab, "grabclipboard", missing)

    with pytest.raises(ClipboardUnavailable):
        read_clipboard_image()


def test_pasted_images_number_the_placeholders():
    images = PastedImages()

    assert images.add(png_bytes()) == "[Image #1]"
    assert images.add(png_bytes()) == "[Image #2]"


def test_pasted_images_return_the_blocks_of_the_present_placeholders():
    images = PastedImages()
    first = png_bytes(color=(1, 1, 1))
    second = png_bytes(color=(2, 2, 2))
    images.add(first)
    images.add(second)

    blocks = images.blocks_for("看这两张 [Image #2] 与 [Image #1]")

    assert [block["type"] for block in blocks] == ["image", "image"]
    assert [block["data"] for block in blocks] == [
        base64.b64encode(second).decode("ascii"),
        base64.b64encode(first).decode("ascii"),
    ]
    assert {block["mimeType"] for block in blocks} == {"image/png"}


def test_pasted_images_drop_the_image_of_a_removed_placeholder():
    images = PastedImages()
    images.add(png_bytes())

    assert images.blocks_for("占位被删掉了") == []


def test_pasted_images_ignore_a_placeholder_without_an_image():
    images = PastedImages()
    images.add(png_bytes())

    assert images.blocks_for("[Image #10]") == []


def test_pasted_images_keep_the_numbered_placeholders_apart():
    images = PastedImages()
    for _ in range(11):
        images.add(png_bytes())

    blocks = images.blocks_for("[Image #11] 与 [Image #1]")

    assert len(blocks) == 2


def test_pasted_images_accept_twenty_images():
    images = PastedImages()
    for _ in range(20):
        images.add(png_bytes())
    text = " ".join(f"[Image #{number}]" for number in range(1, 21))

    assert len(images.blocks_for(text)) == 20


def test_pasted_images_reject_more_than_twenty_images():
    images = PastedImages()
    for _ in range(21):
        images.add(png_bytes())
    text = " ".join(f"[Image #{number}]" for number in range(1, 22))

    with pytest.raises(ValueError):
        images.blocks_for(text)


def test_pasted_images_clear_drops_the_images():
    images = PastedImages()
    images.add(png_bytes())

    images.clear()

    assert images.blocks_for("[Image #1]") == []
    assert images.add(png_bytes()) == "[Image #2]"


def test_pasted_image_blocks_pass_user_input_validation():
    images = PastedImages()
    images.add(png_bytes())

    blocks = images.blocks_for("[Image #1]")
    user_input = UserInput(({"type": "text", "text": "hello"}, *blocks))

    assert user_input.blocks[1]["type"] == "image"
    assert user_input.blocks[1]["mimeType"] == "image/png"
    assert base64.b64decode(user_input.blocks[1]["data"]) == png_bytes()

def test_edit_text_reports_a_file_that_is_not_utf8(tmp_path):
    script = write_script(tmp_path, BAD_ENCODING_SCRIPT)

    with pytest.raises(EditorError):
        asyncio.run(edit_text("draft", environment=editor_environment(script)))


def test_edit_text_reports_a_temporary_file_that_cannot_be_removed(tmp_path, monkeypatch):
    script = write_script(tmp_path, EDIT_SCRIPT)

    def failing_unlink(self, missing_ok=False):
        raise PermissionError("the file is in use")

    monkeypatch.setattr(Path, "unlink", failing_unlink)

    with pytest.raises(EditorError):
        asyncio.run(edit_text("draft", environment=editor_environment(script)))


def test_edit_text_reports_an_editor_command_that_cannot_be_parsed(tmp_path, monkeypatch):
    def failing(**kwargs):
        raise ValueError("No closing quotation")

    monkeypatch.setattr(cli_editor, "editor_command", failing)

    with pytest.raises(EditorError):
        asyncio.run(edit_text("draft", environment={"VISUAL": "vi"}))


def test_read_clipboard_image_reports_a_clipboard_read_error(monkeypatch):
    monkeypatch.setattr(cli_clipboard, "_system_name", lambda: "windows")

    def failing():
        raise OSError("the clipboard is busy")

    monkeypatch.setattr(cli_clipboard.ImageGrab, "grabclipboard", failing)

    with pytest.raises(ClipboardUnavailable):
        read_clipboard_image()


def test_read_clipboard_image_reports_a_subprocess_error(monkeypatch):
    monkeypatch.setattr(cli_clipboard, "_system_name", lambda: "linux")
    monkeypatch.setattr(cli_clipboard.shutil, "which", lambda name: f"/usr/bin/{name}")

    def failing():
        raise subprocess.CalledProcessError(1, "wl-paste")

    monkeypatch.setattr(cli_clipboard.ImageGrab, "grabclipboard", failing)

    with pytest.raises(ClipboardUnavailable):
        read_clipboard_image()


def test_read_clipboard_image_reports_an_image_that_cannot_be_converted(monkeypatch):
    monkeypatch.setattr(cli_clipboard, "_system_name", lambda: "windows")
    monkeypatch.setattr(cli_clipboard.ImageGrab, "grabclipboard",
                        lambda: Image.new("F", (2, 2)))

    with pytest.raises(ClipboardUnavailable):
        read_clipboard_image()


def test_read_clipboard_image_reports_a_broken_image_file(monkeypatch, tmp_path):
    buffer = io.BytesIO()
    Image.new("RGB", (40, 40)).save(buffer, format="JPEG")
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(buffer.getvalue()[:120])
    monkeypatch.setattr(cli_clipboard, "_system_name", lambda: "windows")
    monkeypatch.setattr(cli_clipboard.ImageGrab, "grabclipboard", lambda: [str(broken)])

    with pytest.raises(ClipboardUnavailable):
        read_clipboard_image()


def test_pasted_images_restore_puts_the_images_back_by_number():
    images = PastedImages()
    images.add(png_bytes(color=(1, 1, 1)))
    images.add(png_bytes(color=(2, 2, 2)))
    blocks = images.image_blocks("[Image #2] 与 [Image #1]")

    restored = PastedImages()
    restored.restore("[Image #2] 与 [Image #1]", blocks)

    assert restored.blocks_for("[Image #1]") == images.blocks_for("[Image #1]")
    # 编号继续递增，不与搬运过来的图片冲突
    assert restored.add(png_bytes()) == "[Image #3]"

def test_pasted_images_restore_ignores_the_blocks_that_are_not_images():
    images = PastedImages()
    images.add(png_bytes())
    blocks = [
        {"type": "resource_link", "uri": "file:///tmp/a.py", "name": "a.py"},
        *images.image_blocks("[Image #1]"),
    ]

    restored = PastedImages()
    restored.restore("[Image #1]", blocks)

    assert restored.blocks_for("[Image #1]") == images.blocks_for("[Image #1]")


def test_read_clipboard_image_reports_a_decompression_bomb(monkeypatch):
    monkeypatch.setattr(cli_clipboard, "_system_name", lambda: "windows")

    def failing():
        raise Image.DecompressionBombError("Image size (400000000 pixels) exceeds limit")

    monkeypatch.setattr(cli_clipboard.ImageGrab, "grabclipboard", failing)

    with pytest.raises(ClipboardUnavailable):
        read_clipboard_image()


def test_read_clipboard_image_reports_a_decompression_bomb_in_a_file(monkeypatch, tmp_path):
    image_path = tmp_path / "shot.png"
    image_path.write_bytes(png_bytes())
    monkeypatch.setattr(cli_clipboard, "_system_name", lambda: "windows")
    monkeypatch.setattr(cli_clipboard.ImageGrab, "grabclipboard", lambda: [str(image_path)])

    def failing(*args, **kwargs):
        raise Image.DecompressionBombError("Image size (400000000 pixels) exceeds limit")

    monkeypatch.setattr(cli_clipboard.Image, "open", failing)

    with pytest.raises(ClipboardUnavailable):
        read_clipboard_image()
