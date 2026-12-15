"""模型选择器只重排展示行，不改变目录、选中项与真实调用。"""

import asyncio
from unittest.mock import AsyncMock

import pytest
from prompt_toolkit.input import create_pipe_input

from box_agent import terminal_models as models
from tests.test_cli_commands import _controller
from tests.test_cli_selector import focused, make_terminal, record_frames, wait_for_frame
from tests.test_terminal_models import catalog_payload, make_session, request_body


def test_picker_groups_version_siblings_without_merging_similar_names():
    names = [
        "Orbit-2.10", "Aero4-Plus", "Orbit-X-2.3", "Orbit 2.3 Lite", "AERO-4",
        "orbit_v2_3", "Orbit2.3-Pro", "Orbit-2", "Orbit-2-Mini", "Aero4-Plus",
    ]
    rows = [{"id": name, "display_name": name, "profile_revision": i} for i, name in enumerate(names)]
    ordered = models.model_picker_order(rows)
    assert [r["profile_revision"] for r in ordered] == [0, 5, 3, 6, 7, 8, 4, 1, 9, 2]
    assert [r["id"] for r in rows] == names


def test_local_profiles_keep_preferred_version_order_and_group_related_variants():
    rows = [{"id": name} for name in ("Orbit-5", "Orbit-4", "Other", "Orbit-5-Lite")]
    assert models.model_picker_order(rows) == [rows[0], rows[3], rows[1], rows[2]]


def test_picker_preserves_unknown_names_and_pins_out_of_catalog_current():
    rows = [{"id": "Orbit-9", "selected": True, "pinned": True}, {"id": "123"},
            {"id": "Unversioned"}, {"id": "Orbit-2"}, {"id": "Arbitrary"}]
    assert models.model_picker_order(rows) == rows


@pytest.mark.asyncio
@pytest.mark.parametrize(("adjust", "expected_level"), [(False, "level_5"), (True, "level_1")])
async def test_model_picker_uses_display_name_keeps_focus_and_applies_filtered_row(
    tmp_path, monkeypatch, adjust, expected_level,
):
    frames = record_frames(monkeypatch)
    payload = catalog_payload()
    chat = payload["data"]["categories"][1]
    effort = chat["models"][0]["params"]
    chat["models"] = [
        {"model_name": "id-a", "display_name": "GLM-5.3"},
        {"model_name": "id-b", "display_name": "GLM-5.4"},
        {"model_name": "id-c", "display_name": "Kimi-K3.1-Pro"},
        {"model_name": "id-d", "display_name": "GLM-5.3-Flash", "params": effort},
    ]
    catalog = models._catalog_chat_models(payload)
    monkeypatch.setattr(models, "_request_model_catalog", AsyncMock(return_value=catalog))
    session, raw = make_session(tmp_path, model="id-c", api_base=models.RACCOON_API_BASE,
                                api_key="fixture-key", auth_file=str(tmp_path / "fixture-auth.json"))
    controller, _ = _controller(tmp_path)
    controller.session = session
    try:
        with create_pipe_input() as pipe:
            controller.terminal = make_terminal(tmp_path, pipe)
            pending = asyncio.create_task(controller.dispatch("/model"))
            await wait_for_frame(frames, lambda frame: "❯ 4. Kimi-K3.1-Pro - id-c ✔" in frame)
            assert "1. GLM-5.3 - id-a" in frames[-1]
            assert "2. GLM-5.3-Flash - id-d" in frames[-1]
            assert "3. GLM-5.4 - id-b" in frames[-1]
            assert controller.choices("/model") == ["id-a", "id-b", "id-c", "id-d"]
            pipe.send_text("flash")
            # 两个可调档时预选偏高档 Deep；左移一步才是 Minimal。
            await wait_for_frame(frames, lambda frame: "Filter: flash" in frame and focused(frame, "Deep"))
            if adjust:
                pipe.send_text("\x1b[D")
                await wait_for_frame(frames, lambda frame: focused(frame, "Minimal"))
            pipe.send_text("\r")
            await asyncio.wait_for(pending, 3)
            body = request_body(session)
            assert body["model"] == "id-d"
            assert body["extra_body"]["raccoon_thinking_level"] == expected_level
    finally:
        await raw.aclose()
