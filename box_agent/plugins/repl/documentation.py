"""Capability-specific manuals; the upstream harness manual is not exposed."""


def manual(capability: str, mode: str | None) -> str:
    common = ("JS variables persist in this capability/mode. Reassign existing names instead of declaring them again. Await every action. "
              "Use top-level await, never top-level return. Await async IIFEs themselves. "
              "Use nodeRepl.write(value) and await nodeRepl.emitImage(bytes) for output. "
              "An action error skips later lines in the cell. After errors, timeouts or cancellation, observe in a separate cell before deciding whether to retry. "
              "Reset clears JS and refs, not application changes. "
              "Use cua.rewriteDocumentation() to read this manual again.\n")
    if capability != "browser":
        raise ValueError("Only browser REPL documentation is available")
    if mode == "managed":
        common += """Tab supports `pressKey(key: string)`, accepting exactly one argument.
Use a single key or a `+`-joined shortcut, e.g. `Return`, `shift+Left`,
or `ctrl+s`. Modifiers: `super`, `ctrl`, `alt`, `shift`.
Use `Backspace` for backward deletion, `ForwardDelete` for forward deletion,
and `plus` for Shift+Equals. Letter key names are case-insensitive; only explicit
`shift` changes letter case (`A` means `a`, `shift+a` means `A`). Shifted symbols
use US key positions. Use `tab.fill(ref, text)` for exact text. Unknown or unsupported keys
are rejected before dispatch.

Named keys accept driver aliases such as `PgDn`, `Bksp`, `Del` (forward delete),
and `KP_Enter`. Leading and trailing whitespace is ignored in key names;
multi-character names also ignore spaces, underscores and hyphens, so
`Page_Down` and `page-down` mean `PageDown`. A literal space or `-` remains a key.

"""
        common += ("Do not pass an options object or a numeric modifiers argument. "
                   "InvalidArguments from pressKey means that key was never sent; "
                   "earlier actions in the same cell can already have taken effect.\n")
    managed = r"""
## Managed browser workflow

Inspect the supported methods with `nodeRepl.write((await cua.getState({emit: false})).browsers[0].tabMethods)`.
This is the managed API inventory; the connection is checked on dispatch. Both
`getTab('current')` and `getTab(id)` return a Tab. Read rendered snapshot text
from `(await tab.getState({emit: false})).dom.text`. For title and URL inspect
the matching row from `await browser.listTabs()`.

Starting with an existing `tab`, assign the result of opening the next page:
`tab = await browser.newTab(url)`. Use that returned handle for the new page.
Opening or closing a tab expires previously listed managed IDs and handles.
A click or selection can update the same tab's URL. Continue with a new snapshot.
An independent redirect, new tab, or ambiguous navigation can change the inventory. On `StaleTab` or
`HandleScopeMismatch`, list again and bind the intended page by its fresh ID.
First inspect `await browser.listTabs()`. Compare the new URL, title and active
status with the intended page. Substitute its newly observed URL in this example:

```js
await (async () => {
  const rows = await browser.listTabs();
  const matches = rows.filter(row => row.url === 'https://example.com/');
  if (matches.length === 1) {
    tab = await browser.getTab(matches[0].id);
  } else {
    nodeRepl.write(rows);
  }
})();
```

Continue only after the binding displays the intended page. With zero or
multiple matches, inspect the inventory before choosing a target. A file
created on disk may still need to be opened in the browser. `getTab(id)`
selects the page and displays its snapshot. Use an element ref from that
snapshot. After an explicit `await tab.activate()`, use `await tab.getState()`
to obtain a fresh ref. After closing the page with `await tab.close()`,
relist before returning to an earlier page.

Fixed handles require host-owned Page identities, checked again at dispatch.
Navigation in the same Page preserves the binding; closing and replacing it
invalidates the old handle even at the same URL. On StableTabIdentityUnavailable
or AmbiguousTab, use the compatible managed_browser_tabs inventory and managed
tools with its fresh index. Do not use the rejected handle for input. A stock
backend cannot support fixed handles or newTab; current is explicitly floating.

Use `await tab.back(); await tab.getState();` to return through this tab's
history. Read the snapshot before picking the next ref.

- `await tab.waitForText('Ready')` waits until matching text is visible.
  `await tab.waitForText('Loading', {state: 'hidden'})` waits until it is hidden
  or absent. The current cell's timeout applies. Read a new snapshot if acting next.
- `await tab.selectOption(ref, 'value')` picks an option in a native select;
  pass an array of strings for a multi-select. Use a fresh select ref.
- `await tab.click(ref, {button: 'right'})` uses the right mouse button.
  `doubleClick: true` requests a double click. `modifiers: ['Alt']`, for example,
  holds a modifier. Options allow left/right/middle and Alt/Control/ControlOrMeta/Meta/Shift.
- If an action reports a page dialog in `Modal state`, use the same tab in
  the next cell, including a current-tab handle when the host verifies the same
  page and dialog. On `DialogTabRequired`, list the tabs, identify the original
  page and bind its fresh ID. Binding displays the pending modal in place of the
  blocked snapshot. Verify the message, then handle the observed page dialog
  with `await tab.handleDialog({accept: false})` to dismiss it, or `{accept: true,
  promptText: 'text'}` for a prompt. Follow the user's intent before accepting;
  observe the page again afterwards. A file chooser uses uploadFile instead.

The desktop host controls panel visibility in either launch mode and can retain
profile cookies across a reset. Verify presentation and login state before reporting them.
When human verification is visible, leave the page open and wait for the user. If the headless
page cannot be shown and switching resets the session, reopen only the original navigation URL.
Never replay the click, form submission or purchase that led to the challenge. After user
confirmation, take a fresh snapshot in the same browser before continuing.

Use tab.hover(ref), tab.pressKey('ctrl+a'), and tab.scroll({deltaY: 450}).
Tab rejects fn, F1–F12, Caps Lock and standalone modifier keys. Use tab.fill(ref, text)
for exact text in a managed input. For example, tab.pressKey('a', {modifiers: 4})
raises InvalidArguments before input; use tab.pressKey('ctrl+a') to select all.
Use at least one nonzero wheel delta. Optional x and y together move the mouse
before scrolling, using observed page coordinates. waitForText accepts only the
state option; set a longer cell deadline with the tool's timeout_ms if needed.
Use tab.evaluate('() => document.title') to execute JS in the page and return its
result. Even read-only evaluate expires element refs. Run
`await tab.evaluate('() => document.title'); await tab.getState();` and select
the new ref for the next click. To read price lines, preserve both newline and
regex escapes across the REPL and page JavaScript parsers:

```js
await tab.evaluate(String.raw`() => {
  const lines = document.body.innerText.split('\n');
  return lines.filter(line => /^\d+\s*元$/.test(line.trim()));
}`);
```

Check the returned values before reporting prices. Use `tab.uploadFile(ref, 'relative/file.txt')` for an observed chooser
control. If the error says a file chooser is already open, call
`tab.uploadFile(null, path)` on the same tab before taking a new snapshot. Do not
click the chooser again. Supply a path or paths in the workspace selected by the user.
Use `tab.getScreenshot()` or `tab.getStateAndScreenshot()` for the visible viewport.
Both emit the image by default. Pass `{emit: false}` to use the returned
screenshot bytes without displaying them.
For BROWSER_VIEW_EMPTY check the intended task and host panel. Inspect layout with
`await tab.evaluate('() => [innerWidth, innerHeight]');`. For a zero viewport,
bring the view back into layout, verify positive dimensions and retry capture once.
With a positive viewport an empty surface, tile or output is a host capture
failure. Keep the page layout intact and report the capture error and only
AX-verifiable facts. For an offscreen target in a
nonzero viewport, scroll, observe and use the new ref before the next click.
""" if mode == "managed" else """
For active-tab work, bind `browser.getTab('current')`. Use `tab.getState()` for
a snapshot and `tab.fill(ref, text)` for an editable field. Use
`await tab.click(ref)` without click options in user mode. Rebind the active
tab and verify page identity after navigation or a focus change.
When asked to open a URL, use `await browser.openAndRead(url);` directly on the user browser.
It opens a new active tab and returns its Gateway extraction in one call. Use the returned
URL, title and body directly. This result does not assign `tab`. If the user also requested an authorized interaction, run only `tab = await browser.getTab('current');` in the next cell. Check the URL and title in that snapshot. If they match the intended page, use the target's fresh ref in the following cell; otherwise stop and ask. The compatibility method `tab.goto(url)` also opens
a new tab. On `url_mismatch`, report the redirect and ask before reading
the active page. For a current-page request compare the binding snapshot with the expected
URL and title first. If they differ, stop and ask before reading the body.

For the current page's article or body, use `await tab.readText();` in a new cell
after binding `tab = await browser.getTab('current');`. It takes no arguments
and displays and returns the Gateway extraction. Check its `url` and `title`
before using the content because the current handle follows the active tab.
`mode: 'full'` provides `content`. If the Gateway returns `mode: 'chunked'`,
only the outline and available summary hint are shown. Report any partial
coverage indicated by `truncated` or `qualityWarning`. If the connector is
unavailable, report the error. Before a later element action, get a fresh snapshot.
"""
    current_page = "For the current page, bind it once: `tab = await browser.getTab('current');`."
    if mode == "managed":
        current_page += (" To open a requested URL in a new managed tab, use "
                         "`tab = await browser.newTab(url);` instead, with the requested URL string. "
                         "Choose one of these entries.")
        current_page += " For a known URL on a bound tab, use `await tab.goto(url); await tab.getState();`."
    return common + f"""
Browser only, mode={mode}. Use call_tool with the browser_repl_js tool_ref from
the current tool description. If missing or expired, use tool_search and call
the returned reference on the next step. Put mode and code inside arguments_json.
If a legacy interface only offers names, use the offered name.

In a fresh REPL, initialize `var browser = await cua.getBrowser('{mode}'); var tab;`.
Use these names separately in both modes. When resuming an existing alias, use
the name that succeeded in this mode.
The current mode's `browserMethods` and `tabMethods` are listed by `await cua.getState()`.
If that initialization just displayed this manual, continue with the existing browser.
{current_page}
A tab binding displays its snapshot (or the pending dialog for a named managed tab). With a snapshot, in the next cell use the existing tab
and the exact ref string shown for the intended control: `await tab.click(ref)`
or `await tab.fill(ref, text)`. Verify the result with `await tab.getState()`.

For a field, fill directly. Clicking first invalidates the ref even in the same cell.
On StaleObservation, in a new cell run only `await tab.getState()` on the intended page.
Read that result, then copy the target's entire ref into the next cell.
Refreshing the snapshot cannot update a ref literal already written in the cell.
Keep temporary names in local scope. Inspect partial effects before resuming a failed cell.

Keep using tab across cells. Reassign an existing name only to change the binding.
Each new snapshot replaces earlier refs, including one produced by getTab on the
same page. After click, fill, goto or a change of active page, observe again and
pick the next ref from the new snapshot. The 'current' handle follows the active page.
Click and fill take only observed opaque r_ refs as targets. Click/fill return undefined.
App APIs and dedicated submit are unavailable.
Do not use click to bypass a required submit authorization.
Existing tools on the same backend remain available for capabilities absent
from this REPL. Before starting such work, discover the exact schema: user
browser_read_section can consume an outline result's session_id and section IDs;
browser_connector_submit requires confirmed=true and explicit authorization;
managed tools provide full-page screenshots, network inspection, dragging and
run_code. Preserve the selected mode/session and take fresh observations/refs
when changing interfaces. Never replay an uncertain input through another tool.
Two modes have separate variables and observations. User cookies remain in the
real browser; managed does not inherit them. After an error verify the outcome in
the selected channel. Follow Web Access Routing for any route change, respecting
explicit browser choices, state dependencies and access restrictions. Bind fresh
tabs and refs in the new channel. User-owned final action constraints still apply.
""" + managed
