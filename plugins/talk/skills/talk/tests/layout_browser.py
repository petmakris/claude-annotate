"""Real-browser layout checks for Talk's pages: a Talk server on a free port, its pages opened in headless Chromium
(Playwright) at phone and desktop size, light and dark, and generic invariants read with getBoundingClientRect and
getComputedStyle. The other page tests (call_page.py) run the page's JavaScript on a DOM with no layout, so a bug that
only shows in a laid-out page (a bubble that shows half a line, a control pushed past the edge) is found here.

The selectors are structural (`.phead > *`, `.compose`, `.qt`), not ids, so they hold after a header or a start page is
redesigned. The whole run is done by `measure_all()` in one worker thread (one browser, a fresh context per page, the
colour scheme switched on the loaded page), and the tests read its answers; it never touches port 8766."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

INSTALL = "uv run --with playwright==1.60.0 python -m playwright install chromium"

VIEWPORTS = {"phone": (390, 844), "desktop": (1400, 900)}
SCHEMES = ("light", "dark")
STATES = ("start", "call", "plus-sheet", "settings", "notes-pop", "notes", "past-note", "account-card")

# What a page is judged on. `HEADERS` and `BARS` are the structural names of the top row and the message bar.
HEADERS = ".phead, header, .head"
BARS = ".compose"
MIN_TARGET = 32

MEASURE_JS = """
([headers, bars, minTarget]) => {
  const out = {sideways: [], header: [], bar: [], clamp: [], small: [], clipped: [], seethrough: [], squeezed: [], seen: {header: 0, bar: 0, clamp: 0}};
  const vw = window.innerWidth;
  const shown = el => {
    const cs = getComputedStyle(el), r = el.getBoundingClientRect();
    return cs.display !== "none" && cs.visibility !== "hidden" && +cs.opacity > 0 && r.width > 0 && r.height > 0;
  };
  const inHidden = el => !!el.closest("[hidden], [inert], [aria-hidden=true]");
  const name = el => el.tagName.toLowerCase() + (el.id ? "#" + el.id : "") +
    (typeof el.className === "string" && el.className.trim() ? "." + el.className.trim().split(/\\s+/).join(".") : "");
  const box = r => `${Math.round(r.left)},${Math.round(r.top)} ${Math.round(r.width)}x${Math.round(r.height)}`;

  // 1. nothing wider than the viewport, nothing that scrolls the page sideways
  const root = document.scrollingElement;
  if (root.scrollWidth > vw) out.sideways.push(`page scrolls sideways: scrollWidth ${root.scrollWidth} > ${vw}`);
  for (const el of document.body.querySelectorAll("*")) {
    if (!shown(el) || inHidden(el) || el.closest("svg") && el.tagName.toLowerCase() !== "svg") continue;
    const r = el.getBoundingClientRect();
    if (r.width > vw + 1) out.sideways.push(`${name(el)} is ${Math.round(r.width)} px wide in a ${vw} px window`);
  }

  // 2. the controls of a row do not overlap and stay inside it
  const row = (selector, key) => {
    for (const host of document.querySelectorAll(selector)) {
      if (!shown(host) || inHidden(host)) continue;
      const hr = host.getBoundingClientRect();
      const kids = [...host.children].filter(k => shown(k) && !inHidden(k) && getComputedStyle(k).position !== "absolute");
      out.seen[key] += kids.length;
      for (const k of kids) {
        const r = k.getBoundingClientRect();
        if (r.left < hr.left - 1 || r.right > hr.right + 1 || r.top < hr.top - 1 || r.bottom > hr.bottom + 1)
          out[key].push(`${name(k)} (${box(r)}) leaves ${name(host)} (${box(hr)})`);
      }
      for (let i = 0; i < kids.length; i++) for (let j = i + 1; j < kids.length; j++) {
        const a = kids[i].getBoundingClientRect(), b = kids[j].getBoundingClientRect();
        const w = Math.min(a.right, b.right) - Math.max(a.left, b.left), h = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        if (w > 1 && h > 1) out[key].push(`${name(kids[i])} (${box(a)}) overlaps ${name(kids[j])} (${box(b)})`);
      }
    }
  };
  row(headers, "header");
  row(bars, "bar");

  // 3. a line-clamped bubble shows whole lines: no line of its text crosses the edge where the clip cuts
  for (const el of document.querySelectorAll("*")) {
    const cs = getComputedStyle(el);
    if (!(cs.webkitLineClamp && cs.webkitLineClamp !== "none") || !shown(el)) continue;
    out.seen.clamp++;
    const r = el.getBoundingClientRect();
    const clip = r.bottom - parseFloat(cs.borderBottomWidth);   // overflow clips at the padding edge: a border is outside it
    const range = document.createRange(); range.selectNodeContents(el);
    for (const line of range.getClientRects()) {
      if (line.height < 1) continue;
      if (line.top < clip - 1 && line.bottom > clip + 1)
        out.clamp.push(`${name(el)}: a line (${Math.round(line.top)}..${Math.round(line.bottom)}) crosses the visible bottom ${Math.round(clip)}`);
    }
  }

  // 4. every control of the header and the bar is a target of at least minTarget px
  for (const host of document.querySelectorAll(headers + "," + bars)) {
    if (!shown(host) || inHidden(host)) continue;
    for (const c of host.querySelectorAll("button, a[href], [role=button]")) {
      if (!shown(c) || inHidden(c)) continue;
      const r = c.getBoundingClientRect();
      if (r.width < minTarget - 0.5 || r.height < minTarget - 0.5)
        out.small.push(`${name(c)} is ${Math.round(r.width)}x${Math.round(r.height)} px`);
    }
  }

  // 5. text is not cut at the side: the user's bubbles and the answers
  for (const el of document.querySelectorAll(".qt, .at")) {
    if (!shown(el) || inHidden(el)) continue;
    if (el.scrollWidth > el.clientWidth + 1) out.clipped.push(`${name(el)} scrollWidth ${el.scrollWidth} > clientWidth ${el.clientWidth}`);
  }

  // 6. an open popover is read over the page: its ground is solid, so the words under it never show through (a blur that the
  //    browser does not apply leaves them sharp; 12 December 2026, the Notes popover over a question)
  for (const el of document.querySelectorAll(".pop")) {
    if (!shown(el) || inHidden(el) || !el.textContent.trim()) continue;
    const m = getComputedStyle(el).backgroundColor.match(/rgba?\(([^)]+)\)/), parts = m ? m[1].split(",").map(Number) : [];
    const alpha = parts.length === 4 ? parts[3] : (m ? 1 : 0);
    if (alpha < 0.97) out.seethrough.push(`${name(el)} background ${getComputedStyle(el).backgroundColor}`);
  }
  // 7. a chip beside the title shows its whole word or is not shown: a pill squeezed to one letter read as broken (12 December 2026)
  for (const el of document.querySelectorAll(".mchip, .pchip")) {
    if (!shown(el) || inHidden(el)) continue;
    if (el.scrollWidth > el.clientWidth + 1) out.squeezed.push(`${name(el)} "${el.textContent}" shows ${el.clientWidth} of ${el.scrollWidth} px`);
  }
  return out;
}
"""

LONG_QUESTION = "\n".join(
    f"Point {n}: what does the server do when the phone loses its signal in the middle of a long recording, and how "
    f"does the page tell me?" for n in range(1, 10))
LONG_ANSWER = ("It keeps what it heard and says so. Details are at https://example.com/a/very/long/address/that/has/no/"
               "break/in/it/at/all/so/the/line/must/wrap/or/scroll?with=a&query=string&and=more&and=more. "
               "Then it carries on. " * 3)


def make_data(server, root):
    """A few notes on disk, one open call with a conversation, and the ids the pages are opened by."""
    import talk
    import talk_notes
    from helpers import add_call

    notes = talk.DATA_DIR / "notes"
    for n in range(1, 6):
        note = {"id": f"past{n}", "kind": ("dictated", "refined", "talked")[n % 3], "title": f"Past note {n}",
                "first_words": "A past note whose first words are long enough to wrap onto a second line on a phone " * (n % 2 + 1),
                "started": 1000.0 * n, "updated": 1000.0 * n + 5, "state": "ended", "ended": "done", "session": None,
                "folder": None, "has_prompt": bool(n % 2)}
        talk_notes.write(notes, note["id"], note, {"call": note["id"], "field": "", "entries": [
            {"id": 0, "who": "you", "text": LONG_QUESTION}, {"id": 1, "who": "claude", "text": LONG_ANSWER}]})
    call = add_call(server, root, topic="Layout check")
    call.add("you", "Hello, are you there?")
    call.add("claude", "Yes. " + LONG_ANSWER)
    call.add("you", LONG_QUESTION)
    call.add("claude", "Short answer.")
    call.add("you", "A short one again.")
    full = add_call(server, root, call_id="cardcall", token="cardtok", topic="Account full")   # a note whose account is full, with two others to go on in (the card of board 3)
    full.add("you", "Help me learn more please on the topic.")
    full.add("claude", "Short answer.")
    full.add("you", "And the pond, please.")
    full.account_name = "sandy"
    full.account_card = {"account": "sandy", "until": 2e9, "why": "limit",
                         "others": [{"name": "petros", "percent": 53.0}, {"name": "dora", "percent": 91.0}]}
    return {"call": call.id, "past": "past1", "card": full.id}


def _measure(base, ids):
    """Every state at every size and scheme: {(state, size, scheme): {invariant: [what broke]}}."""
    from playwright.sync_api import Error, sync_playwright

    urls = {"start": "/", "call": f"/c/{ids['call']}", "plus-sheet": f"/c/{ids['call']}", "settings": f"/c/{ids['call']}",
            "notes-pop": f"/c/{ids['call']}",
            "notes": "/notes", "past-note": f"/n/{ids['past']}", "account-card": f"/c/{ids['card']}"}
    clicks = {"plus-sheet": "#tools", "settings": "#gear", "notes-pop": ".phead button[aria-haspopup], .phead [aria-controls]"}
    results = {}
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Error as err:
            if "xecutable doesn't exist" in str(err) or "playwright install" in str(err):
                return {"skip": f"Chromium for Playwright is not installed; install it with: {INSTALL}"}
            raise
        try:
            for size, (w, h) in VIEWPORTS.items():
                for state in STATES:
                    ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=1)
                    page = ctx.new_page()
                    page.goto(base + urls[state])
                    page.wait_for_selector(".phead, #list li", timeout=10000)   # the page has drawn its header or its list of notes
                    if state in ("call", "plus-sheet", "settings", "notes-pop"):
                        page.wait_for_selector(".qt.clamped", timeout=10000)
                    if state == "past-note":
                        page.wait_for_selector(".qt.clamped", timeout=10000)
                    if state == "account-card":
                        page.wait_for_selector("#acctcard:not([hidden]) button", timeout=10000)
                    if state in clicks:
                        page.click(clicks[state])
                        page.wait_for_timeout(300)   # the sheet's own slide
                    for scheme in SCHEMES:
                        page.emulate_media(color_scheme=scheme)
                        results[(state, size, scheme)] = page.evaluate(MEASURE_JS, [HEADERS, BARS, MIN_TARGET])
                    if state == "past-note" and size == "phone":
                        # The crowded header: a long title, the persona's chip and the machine's with its account, at 390 px.
                        page.evaluate("""() => { const m = document.getElementById('mchip'), p = document.getElementById('pchip');
                          document.getElementById('topic').textContent = 'A past session whose title is far too long for one line';
                          m.textContent = 'main \u00b7 sandy'; m.hidden = false; p.textContent = 'Meetings persona'; p.hidden = false;
                          fitChips(); }""")
                        page.wait_for_timeout(100)
                        results["chips-crowded"] = page.evaluate(MEASURE_JS, [HEADERS, BARS, MIN_TARGET])
                    if state == "call" and size == "phone":
                        # The check itself must be able to fail: the rule as it was before a43c5ed (the bottom space
                        # as padding) shows half of a seventh line, and the clamp invariant has to see it.
                        page.add_style_tag(content=".qt.clamped{padding-bottom:8px !important;border-bottom:0 !important}")
                        results["before-a43c5ed"] = page.evaluate(MEASURE_JS, [HEADERS, BARS, MIN_TARGET])
                    ctx.close()
        finally:
            browser.close()
    return results


def measure_all(tmp_root):
    """Starts a Talk server on a free port (fake speech, scratch data), measures every page, stops it."""
    import pytest

    try:
        import playwright  # noqa: F401
    except ImportError:
        pytest.skip(f"playwright is not installed; run the suite with requirements-test.txt, or: {INSTALL}")
    from helpers import served_server

    with served_server() as (server, info):
        ids = make_data(server, tmp_root)
        with ThreadPoolExecutor(max_workers=1) as pool:   # a thread of its own: no Playwright loop is left on the worker's main thread
            got = pool.submit(_measure, f"http://127.0.0.1:{info['port']}", ids).result(120)
    if "skip" in got:
        pytest.skip(got["skip"])
    return got
