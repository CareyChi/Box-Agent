"""从 Box-Agent 上游固定版本同步 PDF 与 PPT 设计脚本的 UTF-8 适配。

同步后用 update_ppt_design_provenance.py --version 0.6.11 登记该版设计包。
"""
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
PIN = "572e07529c5f497a8efffb37117723cf650fb3a5"
PDF = "document-skills/pdf/scripts/"
DESIGN = "presentation-design/skills/"
EDITS = {
    PDF + "create_validation_image.py": ("open(fields_json_path, 'r')", "open(fields_json_path, 'r', encoding='utf-8')", 1),
    PDF + "fill_pdf_form_with_annotations.py": ('open(fields_json_path, "r")', 'open(fields_json_path, "r", encoding="utf-8")', 1),
    DESIGN + "sn-ppt-design-entry/scripts/pdf_figures.py": (".read_text()", '.read_text(encoding="utf-8")', 2),
    DESIGN + "sn-ppt-dsl/tests/test_repair_069.py": (".read_text()", '.read_text(encoding="utf-8")', 1),
}


def sync() -> None:
    pending = {}
    for relative, (before, after, count) in EDITS.items():
        path = "box_agent/skills/" + relative
        original = subprocess.check_output(["git", "cat-file", "blob", f"{PIN}:{path}"], cwd=ROOT)
        if original.count(before.encode()) != count:
            raise ValueError(f"请检查上游文件：{relative}")
        updated = original.replace(before.encode(), after.encode())
        target = ROOT / path
        current = target.read_bytes().replace(b"\r\n", b"\n")
        if current == updated:
            continue
        if current != original:
            raise ValueError(f"本地版本与固定来源不符：{relative}")
        pending[target] = updated
    for target, content in pending.items():
        target.write_bytes(content)


if __name__ == "__main__":
    sync()
