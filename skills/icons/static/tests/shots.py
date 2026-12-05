"""Screenshots of the picker page on the fixture library, narrow (390) and wide (1440), against the fake daemon.

    uv run --with playwright python skills/icons/static/tests/shots.py --out .scratch/shots [--only s2]

Each shot starts the fake daemon on a free port with one scenario (fixture.mjs), opens the page, does what
the shot needs, and saves a PNG. The page is read through the daemon's own routes, so this is the page as
it is served. Outside the pytest suite, which starts no browser.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def start(scenario: str) -> tuple[subprocess.Popen, dict]:
    proc = subprocess.Popen(["node", str(HERE / "fake-daemon.mjs"), "--scenario", scenario, "--port", "0"],
                            stdout=subprocess.PIPE, text=True)
    info = json.loads(proc.stdout.readline())
    return proc, info


def type_query(page, text):
    page.fill("#q", text)
    page.wait_for_timeout(150)


def s1(p):
    type_query(p, "camera")
    p.click('.t[data-ref="shared-glossy/camera"]')


def s2(p):
    p.wait_for_selector(".slot")
    # bank and wallet picked, then the tooth slot is open with its shortlist
    for ask in ("bank", "wallet"):
        p.click(f'.slot[data-slot="{ask}"]')
        p.click(".t >> nth=0")
        p.click("[data-act=use]")
    p.click('.slot[data-slot="tooth"]')
    p.click(".t >> nth=0")


def s3_card(p):
    p.click("#pill")
    p.click('.slot[data-slot="tooth"]')
    p.click(".t >> nth=0")


def s3_browse(p):
    type_query(p, "camera")


def s5(p):
    p.wait_for_selector(".cands")


def s5_working(p):
    p.wait_for_selector(".spin")


def s7(p):
    p.click("[data-tab=requests]")


def s14(p):
    p.click("[data-tab=requests]")
    p.click('[data-rreq="r-90aa"]')


def s16(p):
    p.wait_for_selector(".rtable")


def s15(p):
    type_query(p, "watch")
    p.click('.t[data-ref="fluent/watch"]')
    p.click("[data-act=retire]")


def s8(p):
    p.wait_for_selector(".ban")


LAYOUT_JS = """
(width) => {
  const out = [];
  if (!document.querySelector('.b-view')) return out;
  const v = document.documentElement;
  if (v.scrollWidth !== width) out.push(`scrollWidth ${v.scrollWidth} != ${width}`);
  if (width > 900) {
    // each column's left edge is equal on every row of Limits, By source and Recent draws
    for (const [sel, head] of [["#b-r3 .b-lg", ".b-head"], ["#b-r6 .b-sg", ".b-head"], ["#b-r7 .b-dg", ".b-head"]]) {
      const rows = [...document.querySelectorAll(sel)];
      const cols = rows.map((r) => [...r.children].filter((c) => c.offsetParent !== null && !/b-pairv|b-chev|b-nl/.test(c.className)).map((c) => Math.round(c.getBoundingClientRect().left)));
      const n = Math.min(...cols.map((c) => c.length));
      for (let i = 0; i < n; i++) {
        const xs = new Set(cols.map((c) => c[i]));
        if (xs.size > 1) out.push(`${sel} column ${i} left edges differ: ${[...xs].join(",")}`);
      }
    }
  }
  // tap targets: at least 40 px in both directions on the controls of the Budget tab and the header
  for (const el of document.querySelectorAll("#b-r1 button, #b-card button, .tab, .b-seg button, .b-row")) {
    if (el.offsetParent === null) continue;
    const r = el.getBoundingClientRect();
    if (r.height < 39.5 || r.width < 39.5) out.push(`small target ${el.className || el.tagName} ${Math.round(r.width)}x${Math.round(r.height)}`);
  }
  return out;
}
"""


def budget(page):
    page.wait_for_selector(".b-view, .rempty", timeout=8000)
    page.wait_for_timeout(300)


def budget_card(page):
    budget(page)
    page.click('#b-r3 .b-row >> nth=3')


def budget_switch(page):
    budget(page)
    page.click(".b-pw")


def budget_dialog(page):
    page.click("[data-tab=draw]")
    page.fill("#subject", "pocket watch")
    page.click("#draw")
    page.wait_for_selector("#b-modal")


BUDGET = ["ok", "warn", "confirm", "blocked", "paused", "pause-requested", "unreadable", "stale", "test", "google-none", "google-isolated"]
SHOTS = {
    "s1-wide": ("s1", 1440, s1),
    "s1-narrow": ("s1", 390, s3_browse),
    "s2-wide": ("s2", 1440, s2),
    "s3-narrow-card": ("s3", 390, s3_card),
    "s5-ready-wide": ("s5", 1440, s5),
    "s5-ready-narrow": ("s5-narrow", 390, s5),
    "s5-fake-wide": ("s5-fake", 1440, s5),
    "s5-fake-narrow": ("s5-fake-narrow", 390, s5),
    "s5-working-wide": ("s5-working", 1440, s5_working),
    "s5-kept-wide": ("s5-kept", 1440, lambda p: p.click("[data-tab=draw]")),
    "s7-wide": ("s7", 1440, s7),
    "s7-narrow": ("s7", 390, s7),
    "s14-wide": ("s14", 1440, s14),
    "s14-narrow": ("s14", 390, s14),
    "s15-wide": ("s1", 1440, s15),
    "s16-wide": ("s16", 1440, s16),
    "s16-narrow": ("s16", 390, s16),
    "s8-wide": ("s8", 1440, s8),
}
for _k in BUDGET:
    SHOTS[f"budget-{_k}-wide"] = (f"budget-{_k}", 1440, budget)
    SHOTS[f"budget-{_k}-narrow"] = (f"budget-{_k}-narrow", 390, budget)
SHOTS["budget-limit-card-narrow"] = ("budget-warn-narrow", 390, budget_card)
SHOTS["budget-switch-card-narrow"] = ("budget-ok-narrow", 390, budget_switch)
SHOTS["budget-switch-card-wide"] = ("budget-ok", 1440, budget_switch)
SHOTS["budget-confirm-dialog-wide"] = ("budget-confirm", 1440, budget_dialog)
SHOTS["budget-confirm-dialog-narrow"] = ("budget-confirm-narrow", 390, budget_dialog)
SHOTS["budget-requests-approval-wide"] = ("budget-req-approval", 1440, lambda p: (p.click("[data-tab=requests]"), p.click('[data-rreq="r-91bb"]')))
SHOTS["budget-requests-parked-wide"] = ("budget-req-parked", 1440, lambda p: (p.click("[data-tab=requests]"), p.click('[data-rreq="r-92cc"]')))
SHOTS["budget-requests-billed-wide"] = ("budget-req-billed", 1440, lambda p: (p.click("[data-tab=requests]"), p.click('[data-rreq="r-93dd"]')))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=".scratch/shots")
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    from playwright.sync_api import sync_playwright

    failures = 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for name, (scenario, width, steps) in SHOTS.items():
            if args.only and args.only not in name:
                continue
            proc, info = start(scenario)
            try:
                ctx = browser.new_context(viewport={"width": width, "height": 900 if width > 600 else 844}, device_scale_factor=1)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
                page.on("console", lambda m, errors=errors: errors.append(m.text) if m.type == "error" else None)
                page.goto(info["url"] + info["hash"])
                page.wait_for_selector(".t, .rtable, .cands, .empty-note, .askcard, .b-view", timeout=8000)
                page.wait_for_timeout(300)
                steps(page)
                page.wait_for_timeout(300)
                if name.startswith("budget"):
                    errors += page.evaluate(LAYOUT_JS, width)
                page.screenshot(path=str(out / f"{name}.png"), full_page=name.startswith(("s5", "s7", "s15", "budget")) and "dialog" not in name)
                print(("FAIL " if errors else "ok   ") + name + (" " + "; ".join(errors[:3]) if errors else ""))
                failures += bool(errors)
                ctx.close()
            except Exception as e:  # keep going: one shot failing must not hide the rest
                print(f"FAIL {name}: {str(e)[:300]}")
                failures += 1
            finally:
                proc.terminate()
        browser.close()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
