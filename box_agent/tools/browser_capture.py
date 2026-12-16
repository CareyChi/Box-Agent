"""在隔离 Python 内核中预置的本地网页原生截图函数。"""

# 沙箱与宿主的 Python 环境相互独立，和内核的其他启动代码一样传送源码，
# 不向沙箱暴露宿主包路径、连接或文件写入权限。
CAPTURE_SETUP = """
def box_capture(send, *, detail=False, region=None):
    \"\"\"使用同步 CDP send(method, params) 抓取可见页面，返回 JPEG 或局部 PNG 字节。\"\"\"
    import base64
    import math

    def positive(value):
        return type(value) in (int, float) and math.isfinite(value) and value > 0

    view = send('Page.getLayoutMetrics', {})['cssVisualViewport']
    dpr = send('Runtime.evaluate', {
        'expression': 'window.devicePixelRatio', 'returnByValue': True,
    })['result']['value']
    w, h = view['clientWidth'], view['clientHeight']
    if not all(positive(n) for n in (w, h, dpr)):
        raise ValueError('Invalid browser viewport or device pixel ratio')
    x = y = 0
    params = {'fromSurface': True, 'captureBeyondViewport': False}
    if region is None:
        scale = min(1.0, (1280 if detail else 1080) / (max(w, h) * dpr))
        params.update(format='jpeg', quality=75)
    else:
        if not isinstance(region, (tuple, list)) or len(region) not in (2, 4):
            raise ValueError('Expected region=(x, y) or (x, y, width, height) in viewport CSS pixels')
        x, y = region[:2]
        if not all(type(n) in (int, float) and 0 <= n < limit for n, limit in ((x, w), (y, h))):
            raise ValueError('Crop origin outside viewport')
        width, height = region[2:] if len(region) == 4 else ((640 if detail else 480) / dpr, 360 / dpr)
        if not positive(width) or not positive(height):
            raise ValueError('Crop dimensions must be positive')
        w, h = min(width, w - x), min(height, h - y)
        if max(w, h) * dpr > 1568 or min(w, h) * dpr < 1:
            raise ValueError('Choose a visible crop between 1 and 1568 device pixels per side')
        scale = 1
        params.update(format='png')
    params['clip'] = {'x': view['pageX'] + x, 'y': view['pageY'] + y,
                      'width': w, 'height': h, 'scale': scale}
    return base64.b64decode(send('Page.captureScreenshot', params)['data'], validate=True)


def box_capture_cdp(connection, *, detail=False, region=None):
    \"\"\"Capture a local page through an existing, dedicated Chromium WebSocket.\"\"\"
    import ipaddress
    import json
    import re
    import secrets
    import time
    from urllib.parse import urlsplit

    # websocket-client is provided by the managed CLI Python; websockets.sync
    # retains the request metadata and accepts a per-receive timeout.
    socket = getattr(connection, 'sock', None)
    websocket_client = socket is not None and callable(getattr(connection, 'gettimeout', None))
    peer = socket.getpeername() if websocket_client else getattr(connection, 'remote_address', None)
    request = getattr(connection, 'request', None)
    path = getattr(request, 'path', None)
    if (not peer or not ipaddress.ip_address(peer[0]).is_loopback
            or (path is not None and not re.fullmatch(r'/devtools/page/[A-Za-z0-9_-]+', path))):
        raise ValueError('Expected an existing loopback Chromium page socket')

    def receive(timeout):
        if not websocket_client:
            return connection.recv(timeout=timeout)
        original = connection.gettimeout()
        try:
            connection.settimeout(timeout if original is None else min(timeout, original))
            return connection.recv()
        finally:
            connection.settimeout(original)

    next_id = secrets.randbelow(1_000_000_000)

    def send(method, params):
        nonlocal next_id
        next_id += 1
        connection.send(json.dumps({'id': next_id, 'method': method, 'params': params}))
        deadline = time.monotonic() + 10
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Chromium did not return a capture response in time')
            reply = json.loads(receive(remaining))
            if not isinstance(reply, dict) or reply.get('id') != next_id:
                continue
            if not isinstance(reply.get('result'), dict) or 'error' in reply:
                raise RuntimeError(f'Chromium capture failed at {method}')
            return reply['result']

    def local_target():
        # Report the connected target only; do not enumerate or attach to tabs.
        info = send('Target.getTargetInfo', {}).get('targetInfo', {})
        location = info.get('url', '')
        url = urlsplit(location)
        if (info.get('type') != 'page' or not info.get('targetId')
                or not ((url.scheme == 'file' and url.netloc in ('', 'localhost') and not url.path.startswith('//'))
                        or (url.scheme in ('http', 'https') and url.hostname in ('localhost', '127.0.0.1', '::1')))):
            raise ValueError('This capture helper accepts local pages only')
        return info['targetId'], location

    target = local_target()
    data = box_capture(send, detail=detail, region=region)
    if local_target() != target:
        raise ValueError('Chromium navigated during capture; no image returned')
    return data
"""
