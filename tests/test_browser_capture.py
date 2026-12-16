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


class ConnectedPage:
    def __init__(self, *, addresses=("file:///local-fixture.html",) * 2,
                 peer=("127.0.0.1", 9222), path="/devtools/page/FIXTURE", target_type="page"):
        import json
        from types import SimpleNamespace

        self.remote_address = peer
        self.request = SimpleNamespace(path=path)
        self.addresses = iter(addresses)
        self.target_type = target_type
        self.requests = []
        self.pending = []
        self.capture_params = []
        self.send_capture = cdp(self.capture_params)
        self.json = json

    def send(self, message):
        request = self.json.loads(message)
        self.requests.append(request)
        method, parameters = request["method"], request["params"]
        if method == "Target.getTargetInfo":
            assert parameters == {}
            result = {"targetInfo": {"url": next(self.addresses), "type": self.target_type, "targetId": "FIXTURE"}}
        else:
            result = self.send_capture(method, parameters)
        self.pending.extend([
            {"method": "Page.frameResized", "params": {}},
            {"id": request["id"], "result": result},
        ])

    def recv(self, timeout):
        assert 0 < timeout <= 10
        return self.json.dumps(self.pending.pop(0))


class ManagedSocket(ConnectedPage):
    """Use the same interface as websocket-client in the managed sandbox."""
    def __init__(self, **options):
        from types import SimpleNamespace

        super().__init__(**options)
        self.sock = SimpleNamespace(getpeername=lambda: self.remote_address)
        del self.request
        self.timeout = 2

    def gettimeout(self):
        return self.timeout

    def settimeout(self, timeout):
        self.timeout = timeout

    def recv(self):
        return super().recv(self.timeout)


@pytest.mark.parametrize("connection", [ConnectedPage, ManagedSocket])
def test_existing_local_page_socket_gets_exact_native_bytes_without_a_bound_sender(connection):
    namespace = {}
    exec(CAPTURE_SETUP, namespace)
    page = connection()
    assert namespace["box_capture_cdp"](page) == b"untouched browser bytes"
    if isinstance(page, ManagedSocket):
        assert page.timeout == 2
    params, = page.capture_params
    assert params["format"] == "jpeg" and params["quality"] == 75
    assert params["clip"]["scale"] == 1080 / 1600
    assert len({r["id"] for r in page.requests}) == len(page.requests) == 5


@pytest.mark.parametrize(("options", "calls", "capture_count"), [
    ({"peer": ("192.0.2.1", 9222)}, 0, 0),
    ({"path": "/devtools/browser/FIXTURE"}, 0, 0),
    ({"target_type": "browser"}, 1, 0),
    ({"addresses": ("https://example.test/",)}, 1, 0),
    ({"addresses": ("file://remote.example/fixture.html",)}, 1, 0),
    ({"addresses": ("file:////remote.example/fixture.html",)}, 1, 0),
    ({"addresses": ("file:///fixture.html", "http://127.0.0.1:8000/other")}, 5, 1),
])
def test_existing_socket_wrapper_never_returns_remote_or_changed_page_image(options, calls, capture_count):
    namespace = {}
    exec(CAPTURE_SETUP, namespace)
    page = ConnectedPage(**options)
    with pytest.raises(ValueError):
        namespace["box_capture_cdp"](page)
    assert len(page.requests) == calls
    assert len(page.capture_params) == capture_count
