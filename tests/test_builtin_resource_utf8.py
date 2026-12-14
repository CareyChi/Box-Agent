"""用 GBK 默认编码读写含非 GBK 字符的资源，不依赖 CI 主机的区域设置。"""
from hashlib import sha256
import json
from pathlib import Path
from queue import Queue
import runpy
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "box_agent/skills"
DESIGN = SKILLS / "presentation-design/skills"
CAPTION = "示例🚲图"


@pytest.fixture
def gbk(tmp_path, monkeypatch):
    original = Path.open

    def path_open(path, mode="r", buffering=-1, encoding=None, errors=None, newline=None):
        if path.is_relative_to(tmp_path) and "b" not in mode and encoding in (None, "locale"):
            encoding = "gbk"
        return original(path, mode, buffering, encoding, errors, newline)

    monkeypatch.setattr(Path, "open", path_open)
    return tmp_path


def test_timing_json_round_trip(gbk):
    script = SKILLS / "presentation-suite/skills/sn-ppt-entry/scripts/timing_helper.py"
    timing = runpy.run_path(str(script))
    path = gbk / "timing.json"
    timing["cmd_record_stage"](path, CAPTION, 0.25)
    timing["cmd_record_stage"](path, CAPTION, 0.75)
    assert json.loads(path.read_bytes())["stages"] == {CAPTION: 1}


def test_pdf_figure_index_and_page_use_same_encoding(gbk):
    script = DESIGN / "sn-ppt-design-entry/scripts/pdf_figures.py"
    figures = runpy.run_path(str(script))
    pdf = gbk / f"{CAPTION}.pdf"
    pdf.write_bytes(b"fixture")
    index = gbk / "index.json"
    figures["write_json"](index, {"source": str(pdf), "sha256": sha256(pdf.read_bytes()).hexdigest(),
                                 "pages": [{"detail": "page.json"}]})
    figures["write_json"](gbk / "page.json", {"figures": [], "text": [{"id": CAPTION}]})
    with pytest.raises(ValueError, match="Unknown items on page 1: .*missing") as error:
        figures["selection"](index, 1, "region", [CAPTION, "missing"], None, gbk / "out.png")
    assert CAPTION not in str(error.value)


def test_cua_config_manual_and_receipt(gbk, monkeypatch):
    from box_agent._vendor.mac_cua.cua_adapter import cua_adapter

    config = gbk / "browser.json"
    config.write_text(json.dumps({"name": CAPTION}, ensure_ascii=False), encoding="utf-8")
    (gbk / "cua_api.md").write_text(CAPTION, encoding="utf-8")
    sent = []

    def serve(service):
        assert service.browser_config == {"name": CAPTION}
        service.start = lambda: None
        service.send = sent.append
        service.inbox = Queue()
        service.inbox.put({"kind": "call", "cell": 1, "id": 1, "method": "documentation"})
        service.inbox.put({"kind": "done", "cell": 1})
        assert not service.execute(CAPTION)["isError"]

    monkeypatch.setattr(cua_adapter, "serve", serve)
    monkeypatch.setattr(cua_adapter.signal, "signal", lambda *_: None)
    monkeypatch.setattr(sys, "argv", ["adapter", "--driver", "fixture", "--script", str(gbk / "worker.mjs"),
                                      "--browser-config", str(config), "--evidence-dir", str(gbk)])
    cua_adapter.main()
    assert sent[-1] == {"kind": "reply", "id": 1, "value": CAPTION}
    receipt, = gbk.glob("*.jsonl")
    assert json.loads(receipt.read_bytes().splitlines()[0])["code"] == CAPTION


@pytest.mark.parametrize("script", ["create_validation_image", "fill_pdf_form_with_annotations"])
def test_pdf_field_scripts_read_utf8(gbk, script):
    from PIL import Image
    from pypdf import PdfReader, PdfWriter

    helper = SKILLS / "document-skills/pdf/scripts" / f"{script}.py"
    module = runpy.run_path(str(helper), init_globals={"open": Path.open})
    fields = gbk / "fields.json"
    fields.write_text(json.dumps({
        "pages": [{"page_number": 1, "image_width": 80, "image_height": 60}],
        "form_fields": [{"page_number": 1, "entry_bounding_box": [10, 10, 55, 20],
                         "label_bounding_box": [10, 25, 55, 35], "entry_text": {"text": CAPTION}}],
    }, ensure_ascii=False), encoding="utf-8")
    if script == "create_validation_image":
        source, output = gbk / "source.png", gbk / "result.png"
        Image.new("RGB", (80, 60), "white").save(source)
        module["create_validation_image"](1, fields, source, output)
        with Image.open(output) as rendered:
            assert rendered.getpixel((10, 10)) == (255, 0, 0)
    else:
        source, output = gbk / "source.pdf", gbk / "result.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=80, height=60)
        writer.write(str(source))
        module["fill_pdf_form"](source, fields, output)
        annotation = PdfReader(output).pages[0]["/Annots"][0].get_object()
        assert annotation["/Contents"] == CAPTION
