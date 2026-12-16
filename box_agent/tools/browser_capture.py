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
"""
