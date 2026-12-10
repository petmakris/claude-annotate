#!/usr/bin/env python3
"""Check a built spotlight in a real browser and capture every part as a PNG.

    uv run --with playwright python check.py <spotlight>.html <review-dir>

At 1440x900 and 390x844 it walks every part and reports: the page scrolling sideways, a part
whose box or focus rings nothing, a ring outside its screen, a balloon off the stage, two
balloons on top of each other, a balloon covering another part's ring, and a card taller than
the stage. It writes <review-dir>/desktop-NN.png and phone-NN.png, one per part, for review
and for pasting into a page that cannot host the HTML. Exits 1 when anything is wrong.
"""
import json
import pathlib
import re
import sys

from playwright.sync_api import sync_playwright

PROBE = """() => {
  const st = document.getElementById('stage'), sr = st.getBoundingClientRect();
  const narrow = st.classList.contains('narrow');
  const shot = st.querySelector('.shot'), fr = shot ? shot.getBoundingClientRect() : null;
  const rings = [...st.querySelectorAll('.ring')].map(r => r.getBoundingClientRect());
  const out = fr ? rings.filter(r => r.left < fr.left - 2 || r.top < fr.top - 2 || r.right > fr.right + 2 || r.bottom > fr.bottom + 2).length : 0;
  const bals = narrow ? [] : [...st.querySelectorAll('.bal')].map(b => b.getBoundingClientRect());
  const off = bals.filter(b => b.left < sr.left - 1 || b.top < sr.top - 1 || b.right > sr.right + 1 || b.bottom > sr.bottom + 1).length;
  const ov = (a, b) => Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left)) * Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
  let stacked = 0, covering = 0;
  bals.forEach((a, i) => { bals.slice(i + 1).forEach(b => { if (ov(a, b) > 40) stacked++; }); rings.forEach(r => { if (ov(a, r) > 0.25 * r.width * r.height) covering++; }); });
  const card = st.querySelector('.card');
  return {
    sideways: document.documentElement.scrollWidth > innerWidth + 1,
    rings: rings.length, ringsOut: out, off, stacked, covering,
    pins: st.querySelectorAll('.pin').length,
    cardClipped: !narrow && !!card && card.scrollHeight > card.clientHeight + 2,
    title: document.getElementById('title').textContent,
  };
}"""


def wants(html_path):
    """Per part: does it ring something, and how many balloons it anchors. Read from the built page's spec."""
    t = pathlib.Path(html_path).read_text()
    spec = json.loads(re.search(r'<script id="spec" type="application/json">(.*?)</script>', t, re.S).group(1).replace('<\\/', '</'))
    out = []
    for s in spec['screens']:
        for st in s['steps']:
            notes = st.get('notes') or []
            out.append((bool(st.get('boxes') or st.get('focus') or notes), len(notes)))
    return out


def main(argv):
    if len(argv) != 3:
        sys.exit(__doc__)
    page_path = pathlib.Path(argv[1]).resolve()
    review = pathlib.Path(argv[2]).resolve()
    review.mkdir(parents=True, exist_ok=True)
    want = wants(page_path)
    faults = []
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        for name, vp in (('desktop', (1440, 900)), ('phone', (390, 844))):
            # dark mode on purpose: a page on a light look must keep its light backdrop there too
            p = b.new_page(viewport={'width': vp[0], 'height': vp[1]}, color_scheme='dark')
            p.goto(page_path.as_uri())
            p.wait_for_function('window.spotlightPage')
            p.wait_for_timeout(400)
            font = p.evaluate("getComputedStyle(document.body).fontFamily")
            body_font = p.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--body')").split(',')[0].strip().strip('\"\'')
            if body_font not in font:
                faults.append(f'{name}: body font is {font}, not the --body font {body_font}')
            bg = p.evaluate("getComputedStyle(document.body).backgroundColor")
            light = p.evaluate("['mist','haze','frost','snow'].some(l => document.body.classList.contains('bd-' + l))")
            if light and bg.startswith('rgb(') and sum(int(v) for v in re.findall(r'\d+', bg)[:3]) < 3 * 128:
                faults.append(f'{name}: the page background is dark ({bg}) in dark mode')
            n = p.evaluate('window.spotlightPage.count')
            for k in range(n):
                p.evaluate(f'window.spotlightPage.go({k})')
                p.wait_for_timeout(300)
                r = p.evaluate(PROBE)
                tag = f"{name} part {k + 1} ({r['title'][:50]})"
                ring_wanted, notes = want[k] if k < len(want) else (False, 0)
                if r['sideways']:
                    faults.append(f'{tag}: the page scrolls sideways')
                if ring_wanted and not r['rings']:
                    faults.append(f'{tag}: its box or focus rings nothing')
                if r['ringsOut']:
                    faults.append(f'{tag}: {r["ringsOut"]} ring(s) outside the screen')
                if r['off']:
                    faults.append(f'{tag}: {r["off"]} balloon(s) off the stage')
                if r['stacked']:
                    faults.append(f'{tag}: {r["stacked"]} pair(s) of balloons on top of each other')
                if r['covering']:
                    faults.append(f'{tag}: a balloon covers a ring')
                if name == 'phone' and notes and r['pins'] < notes:
                    faults.append(f'{tag}: {notes} notes but {r["pins"]} pins')
                if r['cardClipped']:
                    faults.append(f'{tag}: the card is taller than the stage')
                p.screenshot(path=str(review / f'{name}-{k + 1:02d}.png'))
            p.close()
        b.close()
    for f in faults:
        print('FAIL', f)
    print(f'{len(want)} parts checked at 1440 and 390 px, {len(faults)} faults, PNGs in {review}')
    sys.exit(1 if faults else 0)


if __name__ == '__main__':
    main(sys.argv)
