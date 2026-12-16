---
name: webapp-testing
description: Toolkit for interacting with and testing local web applications using Playwright. Supports verifying frontend functionality, debugging UI behavior, capturing browser screenshots, and viewing browser logs.
keywords: [playwright, browser, e2e, test, 浏览器, 测试, 网页测试, ui测试, 自动化测试]
license: Complete terms in LICENSE.txt
---

# Web Application Testing

To test local web applications, write native Python Playwright scripts.

**Helper Scripts Available**:
- `scripts/with_server.py` - Manages server lifecycle (supports multiple servers)

**Always run scripts with `--help` first** to see usage. DO NOT read the source until you try running the script first and find that a customized solution is abslutely necessary. These scripts can be very large and thus pollute your context window. They exist to be called directly as black-box scripts rather than ingested into your context window.

## Decision Tree: Choosing Your Approach

```
User task → Is it static HTML?
    ├─ Yes → Read HTML file directly to identify selectors
    │         ├─ Success → Serve its directory on a dynamic loopback port
    │         │            and use the browser tools with the HTTP URL
    │         └─ Fails/Incomplete → Treat as dynamic (below)
    │
    └─ No (dynamic webapp) → Is the server already running?
        ├─ No → Run: python scripts/with_server.py --help
        │        Then use the helper + write simplified Playwright script
        │
        └─ Yes → Reconnaissance-then-action:
            1. Navigate and wait for networkidle
            2. Take screenshot or inspect DOM
            3. Identify selectors from rendered state
            4. Execute actions with discovered selectors
```

## Example: Using with_server.py

To start a server, run `--help` first, then use the helper:

**Single server:**
```bash
python scripts/with_server.py --server "npm run dev" --port 5173 -- python your_automation.py
```

**Multiple servers (e.g., backend + frontend):**
```bash
python scripts/with_server.py \
  --server "cd backend && python server.py" --port 3000 \
  --server "cd frontend && npm run dev" --port 5173 \
  -- python your_automation.py
```

To create an automation script, include only Playwright logic (servers are managed automatically):
```python
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True) # Always launch chromium in headless mode
    page = browser.new_page()
    page.goto('http://localhost:5173') # Server already running and ready
    page.wait_for_load_state('networkidle') # CRITICAL: Wait for JS to execute
    # ... your automation logic
    browser.close()
```

## Reconnaissance-Then-Action Pattern

1. **Inspect rendered DOM**:
   ```python
   # 在已授权的 execute_code 内核中，对本地 Chromium 页面直接截图。
   from pathlib import Path
   session = page.context.new_cdp_session(page)
   try:
       Path("preview.jpg").write_bytes(box_capture(session.send))
       # 仅在需要检查细节时，按视口 CSS 坐标截取原像素局部。
       # Path("detail.png").write_bytes(box_capture(session.send, region=(x, y)))
   finally:
       session.detach()
   content = page.content()
   page.locator('button').all()
   ```

   `box_capture` 由 `execute_code` 预置，不是普通 Python 脚本的全局函数。同步 CDP 回调返回对应的 result 对象。全景保持 CSS 视口和 DPR，以 JPEG 75 直接截取长边上限 1080 的预览（需要更多细节时用 `detail=True`，上限 1280）。局部 PNG 默认 480×360，`detail=True` 时为 640×360；可用 `region=(x,y,width,height)` 传入 CSS 区域。已保存的图片用 `inspect_images` 检查一次即可。固定动画时间再比较截图。普通 Playwright 脚本中不要改动视口来缩图；没有该助手时可用 `page.screenshot(path="preview.jpg", type="jpeg", quality=75, scale="css")`，注意 CSS 比例本身不是 1080 的尺寸限制。

2. **Identify selectors** from inspection results

3. **Execute actions** using discovered selectors

## Common Pitfall

❌ **Don't** inspect the DOM before waiting for `networkidle` on dynamic apps
✅ **Do** wait for `page.wait_for_load_state('networkidle')` before inspection

❌ **Don't** open local pages with `file://` or reserve a fixed preview port
✅ **Do** start `${BOX_AGENT_PYTHON:-python3} -u -m http.server 0 --bind 127.0.0.1 --directory <dir>` with the background bash tool and read the selected port with `bash_output`. For agent-only validation, use `lifetime="turn"`, open `http://127.0.0.1:<port>/...`, and stop the shell with `bash_kill` in the same turn. When the user explicitly asks to open or inspect the service after the final response, use `lifetime="runtime"`, close only the automation browser after validation, keep the shell running, and report its URL, `bash_id`, and runtime-exit lifetime accurately.

## Best Practices

- **Use bundled scripts as black boxes** - To accomplish a task, consider whether one of the scripts available in `scripts/` can help. These scripts handle common, complex workflows reliably without cluttering the context window. Use `--help` to see usage, then invoke directly. 
- Use `sync_playwright()` for synchronous scripts
- Always close the browser when done
- Use descriptive selectors: `text=`, `role=`, CSS selectors, or IDs
- Add appropriate waits: `page.wait_for_selector()` or `page.wait_for_timeout()`

## Reference Files

- **examples/** - Examples showing common patterns:
  - `element_discovery.py` - Discovering buttons, links, and inputs on a page
  - `static_html_automation.py` - Serving local HTML on an ephemeral loopback port with guaranteed cleanup
  - `console_logging.py` - Capturing console logs during automation
