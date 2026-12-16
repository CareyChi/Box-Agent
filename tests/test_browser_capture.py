"""Local QA captures negotiate their geometry and encoding at the browser."""

import base64

import pytest

from box_agent.plugins.repl.browser import managed_screenshot_arguments
from box_agent.tools.browser_capture import CAPTURE_SETUP


@pytest.fixture
def capture():
    namespace = {}
    exec(CAPTURE_SETUP, namespace)
    return namespace["box_capture"]


def cdp(calls, *, viewport=(1600, 900), dpr=1):
    def send(method, params):
        if method == "Page.getLayoutMetrics":
            return {"cssVisualViewport": {"clientWidth": viewport[0], "clientHeight": viewport[1],
                                          "pageX": 120, "pageY": 230}}
        if method == "Runtime.evaluate":
            assert params == {"expression": "window.devicePixelRatio", "returnByValue": True}
            return {"result": {"value": dpr}}
        assert method == "Page.captureScreenshot"
        calls.append(params)
        return {"data": base64.b64encode(b"untouched browser bytes").decode()}

    return send


@pytest.mark.parametrize("width,height,dpr,detail,long_edge", [
    (1600, 900, 1, False, 1080), (1600, 900, 2, False, 1080),
    (1600, 900, 1.25, True, 1280), (390, 844, 1, False, 844),
])
def test_overview_preserves_css_layout_and_never_upscales(capture, width, height, dpr, detail, long_edge):
    calls = []
    assert capture(cdp(calls, viewport=(width, height), dpr=dpr), detail=detail) == b"untouched browser bytes"
    assert calls == [{"format": "jpeg", "quality": 75, "fromSurface": True, "captureBeyondViewport": False,
                      "clip": {"x": 120, "y": 230, "width": width, "height": height,
                               "scale": long_edge / (max(width, height) * dpr)}}]


@pytest.mark.parametrize("region,dpr,detail,w,h", [
    ((0, 0), 1, False, 480, 360), ((75, 20), 2, True, 320, 180),
    ((1580, 871), 2, False, 20, 29), ((900, 50, 640, 360), 1, False, 640, 360),
])
def test_native_png_is_one_visible_crop_in_scrolled_viewport(capture, region, dpr, detail, w, h):
    calls = []
    assert capture(cdp(calls, dpr=dpr), region=region, detail=detail) == b"untouched browser bytes"
    assert calls == [{"format": "png", "fromSurface": True, "captureBeyondViewport": False,
                      "clip": {"x": region[0] + 120, "y": region[1] + 230, "width": w, "height": h, "scale": 1}}]


@pytest.mark.parametrize("region", [(-1, 2), (0, 900), (1, 2, 3), (1, 2, 0, 4), (1, 1, 1599, 1),
                                    (0, float("nan")), (0, 1, float("inf"), 2)])
def test_bad_crop_does_not_capture(capture, region):
    calls = []
    with pytest.raises(ValueError):
        capture(cdp(calls), region=region)
    assert not calls


def test_managed_mcp_passes_only_declared_screenshot_options():
    properties = {"type": {"enum": ["png"]}}
    schema = {"type": "object", "properties": properties}
    assert managed_screenshot_arguments({}) == managed_screenshot_arguments(schema) == {"type": "png"}
    properties["type"]["enum"].append("jpeg")
    assert managed_screenshot_arguments(schema) == {"type": "jpeg"}
    properties["quality"] = {"type": "integer", "minimum": 1, "maximum": 100}
    assert managed_screenshot_arguments(schema) == {"type": "jpeg", "quality": 75}
    properties["quality"]["exclusiveMaximum"] = 75
    assert managed_screenshot_arguments(schema) == {"type": "jpeg"}
