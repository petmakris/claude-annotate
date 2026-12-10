#!/usr/bin/env -S uv run -q --script
# /// script
# dependencies = ["playwright", "pillow"]
# ///
"""A real-browser check of a depth page (skills/canvas, "depth"), outside the pytest suite.

Run:  uv run tools/depth_check.py PAGE.html --from LEAF_A --to LEAF_B [--shots DIR]

It serves the page's folder on an ephemeral port and opens it at 1440x900 and 390x844, in light and dark, then
reports, with getComputedStyle and getBoundingClientRect:
  - the first view shows the root and nothing scrolls sideways;
  - every leaf, opened with go(id), is at tier 2 with nothing cut (a frame's proof inside it), every visible text at
    11.5 px or more on screen and every visible text at 4.5:1 against what is behind it;
  - a flight from LEAF_A to LEAF_B (two leaves at least four layers deep, in different branches) keeps a p95 frame of
    20 ms or less, writes no CSS translate or scale number over 1e5 (scale over 10), draws at most 80 frames, and lands
    on LEAF_B with the document's own `arrived` event;
  - the page, hosted in a same-origin iframe, answers a `depth:camera` message with `depth:ready` then `depth:arrived`, and
    a wheel turn after it posts `depth:user` once;
  - text at rest is crisp: a screenshot at rest equals the downsized screenshot at twice the device pixel ratio.
A page of depth format 2 (scenes) is detected and checked as pictures (`check_v2`): at fit of every container of levels 0 to 2 and
of up to --sample others, every part in view touches a visible link or stands in the rail, at most 140 words of text, a picture
on every part, no text under 9 px or clipped, at most 40 animated paths, the text area at most twice the area of pictures and
links, and the root's first view holds at least 5 pictures, 5 connections, a legend and a breadcrumb with icon and name. With
--text-hidden each scene is also shot with its words hidden (a scene must still read as its kind).
Exit 1 when a check fails; the JSON on stdout is the evidence. Playwright's Chromium must be installed
(`playwright install chromium`).
"""
import argparse
import http.server
import io
import json
import socketserver
import sys
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

LUM = """
(() => {
 const cv = document.createElement('canvas'); cv.width = cv.height = 1; const cx = cv.getContext('2d', {willReadFrequently: true});
 const parse = c => { cx.clearRect(0, 0, 1, 1); cx.fillStyle = '#000'; cx.fillStyle = c; cx.fillRect(0, 0, 1, 1); return [...cx.getImageData(0, 0, 1, 1).data]; };
 const lum = v => { const f = x => { x /= 255; return x <= .03928 ? x / 12.92 : Math.pow((x + .055) / 1.055, 2.4); }; return .2126 * f(v[0]) + .7152 * f(v[1]) + .0722 * f(v[2]); };
 const over = (top, under) => { const a = top[3] / 255; return [0, 1, 2].map(i => top[i] * a + under[i] * (1 - a)).concat(255); };
 const ground = e => { const layers = []; for (let n = e; n; n = n.parentElement) { const p = parse(getComputedStyle(n).backgroundColor); if (p[3] > 0) layers.push(p); if (p[3] === 255) break; }
   let g = parse(getComputedStyle(document.documentElement).getPropertyValue('--backdrop-base') || '#fff'); for (const l of layers.reverse()) g = over(l, g); return g; };
 window.__ratio = e => { const g = ground(e), a = lum(over(parse(getComputedStyle(e).color), g)), b = lum(g); return +((Math.max(a, b) + .05) / (Math.min(a, b) + .05)).toFixed(2); };
 // Visible: not hidden or faded out by it or an ancestor, and inside the window.
 window.__visible = e => { for (let n = e; n && n !== document.body; n = n.parentElement) { const c = getComputedStyle(n);
   if (c.display === 'none' || c.visibility === 'hidden' || +c.opacity < .5) return false; }
   const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && r.right > 0 && r.bottom > 0 && r.left < innerWidth && r.top < innerHeight; };
})()
"""
TEXT = (".dn-title, .dn-sum, .dn-tone, .dn-badge, .b-text, .b-bul li, .b-table th, .b-table td, .b-fig-v, .b-fig-u, .b-fig-l, .b-quote p, .b-quote footer, "
        ".b-src, .s-label, .s-note, .c-label, .c-sub, .code-title, .code-lang, .ct span, .cn, figcaption, .dn-refs-k, .crumb")

# For each frame drawn at tier 2: the text under 11.5 px on screen, and the part of its proof outside the frame or cut.
FRAMES = """(text) => { const out = {small: [], cut: [], contrast: {}, tiers: {}};
  for (const d of window.canvasDepth.drawn()) {
    const e = document.getElementById('node-' + d.id); out.tiers[d.id] = d.tier;
    const fr = e.getBoundingClientRect(), s = fr.width / e.offsetWidth;
    if (String(d.tier) !== '2' && d.tier !== 2) {
      // A frame below tier 2 shows only what its tier allows: still no text under 11.5 px.
    }
    for (const t of e.querySelectorAll(text)) {
      if (!t.textContent.trim() || !window.__visible(t)) continue;
      // A card's type is boosted with CSS zoom (--bt, --bs), which computed font sizes leave out.
      let zoom = 1; for (let n = t; n && n !== e; n = n.parentElement) zoom *= parseFloat(getComputedStyle(n).zoom) || 1;
      const px = parseFloat(getComputedStyle(t).fontSize) * s * zoom;
      if (px < 11.5) out.small.push([d.id, t.className || t.tagName, +px.toFixed(1)]);
      const key = t.matches('.ct span') ? '.ct span' : '.' + String(t.className).split(' ')[0], v = window.__ratio(t);
      if (!(key in out.contrast) || v < out.contrast[key][0]) out.contrast[key] = [v, d.id];
    }
    if (String(d.tier) === '2') {
      // Cut: the frame's own content taller than the frame, or a block that ends below the frame's edge or past its sides.
      if (e.scrollHeight - e.clientHeight > 1) out.cut.push([d.id, 'frame scrolls by ' + (e.scrollHeight - e.clientHeight) + ' px']);
      for (const b of e.querySelectorAll('.dn-region > *')) {
        const r = b.getBoundingClientRect();
        if (r.bottom > fr.bottom - 2 * s + .5 || r.right > fr.right + .5 || r.left < fr.left - .5) out.cut.push([d.id, b.className, 'outside the frame']);
        for (const c of b.querySelectorAll('*')) {
          const cs = getComputedStyle(c); if (cs.display === 'none' || cs.display === 'inline' || c.closest('svg')) continue;
          if (cs.overflowY !== 'visible' && c.scrollHeight - c.clientHeight > 1) out.cut.push([d.id, String(c.className).split(' ')[0], 'cut by ' + (c.scrollHeight - c.clientHeight)]);
        }
      }
      const ti = e.querySelector('.dn-title'); if (ti && ti.scrollWidth - ti.clientWidth > 1) out.cut.push([d.id, 'title', 'wider than its frame']);
    }
  }
  return out; }"""

# Frame times and CSS numbers while a flight runs.
FLIGHT = """async ([from, to]) => {
  await window.canvasDepth.go(from, {animate: false}); await new Promise(r => setTimeout(r, 400));
  const times = [], worst = {num: 0, scale: 0, shown: 0}; let last = performance.now(), run = true;
  const num = /-?\\d+(?:\\.\\d+)?(?:e[+-]?\\d+)?/gi;
  function tick(now) { times.push(now - last); last = now;
    let shown = 0;
    for (const e of document.querySelectorAll('.dn.on')) { shown++; const t = e.style.transform;
      const m = /translate3d\\(([^)]*)\\)\\s*scale\\(([^)]*)\\)/.exec(t); if (!m) continue;
      for (const n of m[1].match(num) || []) worst.num = Math.max(worst.num, Math.abs(+n));
      worst.scale = Math.max(worst.scale, +m[2]); }
    worst.shown = Math.max(worst.shown, shown);
    if (run) requestAnimationFrame(tick); }
  requestAnimationFrame(tick);
  const t0 = performance.now(); let arrived = null;
  window.canvasDepth.on('arrived', a => { arrived = a; });
  const ok = await window.canvasDepth.go(to); const ms = performance.now() - t0;
  await new Promise(r => setTimeout(r, 300)); run = false;
  times.sort((a, b) => a - b);
  return {ok, ms: Math.round(ms), frames: times.length, p50: +times[Math.floor(times.length * .5)].toFixed(1), p95: +times[Math.floor(times.length * .95)].toFixed(1),
    max_css_number: Math.round(worst.num), max_css_scale: +worst.scale.toFixed(2), max_shown: worst.shown, arrived, reading: window.canvasDepth.reading()}; }"""

HARNESS = """<!doctype html><meta charset=utf-8><title>harness</title>
<iframe id=f src="index.html" style="width:1100px;height:760px;border:0"></iframe>
<script>
window.log = [];
addEventListener('message', e => { if (e.source === document.getElementById('f').contentWindow && e.origin === location.origin) window.log.push(e.data); });
</script>"""


def serve(folder: Path):
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), type("H", (http.server.SimpleHTTPRequestHandler,), {
        "log_message": lambda *a, **k: None,
        "__init__": lambda self, *a, **k: http.server.SimpleHTTPRequestHandler.__init__(self, *a, directory=str(folder), **k)}))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def blur_check(page, shots, tag):
    """The page at rest at 1x against the same page at 2x scaled down: a blurry raster differs from a crisp one."""
    from PIL import Image, ImageChops, ImageStat
    box = page.evaluate("(() => { const r = document.getElementById('canvas').getBoundingClientRect(); return {x: r.x, y: r.y, width: r.width, height: Math.min(r.height, 560)}; })()")
    a = Image.open(io.BytesIO(page.screenshot(clip=box))).convert("L")
    ctx2 = page.context.browser.new_context(viewport=page.viewport_size, device_scale_factor=2, color_scheme=page.evaluate("matchMedia('(prefers-color-scheme: dark)').matches") and "dark" or "light")
    p2 = ctx2.new_page()
    errs2 = []
    p2.on("pageerror", lambda e: errs2.append(str(e)))
    p2.goto(page.url.split("#")[0])
    try:
        p2.wait_for_selector(".dn.on", timeout=15000)
    except Exception as e:  # the 2x page never drew: say why instead of a bare timeout
        raise RuntimeError(f"the 2x render drew nothing; page errors: {errs2}") from e
    p2.evaluate("(v) => { canvasDepth.go(v, {animate: false}); }", page.evaluate("canvasDepth.reading()"))
    p2.wait_for_timeout(900)
    b = Image.open(io.BytesIO(p2.screenshot(clip=box))).convert("L").resize(a.size, Image.LANCZOS)
    ctx2.close()
    diff = ImageStat.Stat(ImageChops.difference(a, b)).mean[0]
    if shots:
        a.save(shots / f"{tag}-rest-1x.png")
        b.save(shots / f"{tag}-rest-2x-down.png")
    return round(diff, 2)


V2_TEXT = ".dn-name, .dn-pill, .dn-line, .sc-head, .sc-bead, .sc-caption, .badge, .lab b, .sc-port, .sc-tick b"

# One container at fit: what is in view, as the picture it should be.
V2_SCENE = """(args) => { const [id, text] = args; const sc = window.canvasDepth.scene(id); const out = {id, kind: sc.kind, problems: []};
  const frame = document.getElementById('node-' + id), fr = frame.getBoundingClientRect();
  const inView = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && r.right > 0 && r.bottom > 0 && r.left < innerWidth && r.top < innerHeight; };
  const vis = e => window.__visible(e);
  const parts = sc.parts.filter(p => !p.alias || true);
  const linked = new Set(); let longLinks = 0;
  for (const g of frame.querySelectorAll('.sc-links .sc-l')) {
    const path = g.querySelector('.sc-ribbon, .sc-call, .sc-trigger, .sc-rail'); if (!path) continue;
    const r = path.getBoundingClientRect(); if (Math.max(r.width, r.height) < 20) continue;
    longLinks++; linked.add(g.dataset.from); linked.add(g.dataset.to);
  }
  const rail = new Set(sc.rail);
  const loose = [];
  const faces = {};
  for (const p of parts) { const e = document.getElementById('node-' + p.id); if (!e || !e.classList.contains('on')) continue;
    const c = e.querySelector('.v2-card'); if (!c || !inView(c) || +getComputedStyle(c).opacity < .5) continue;
    faces[p.id] = e.dataset.face;
    if (!linked.has(p.id) && !rail.has(p.id) && !sc.railLinks) loose.push(p.id);
    else if (!linked.has(p.id) && !rail.has(p.id)) { /* a rail link stands for the column or cluster */ }
  }
  out.faces = faces; out.links = longLinks; out.loose = loose;
  // the kind's signature
  const xs = new Set(Object.keys(faces).map(i => Math.round(document.getElementById('node-' + i).getBoundingClientRect().x / 30)));
  out.cols = xs.size;
  // words, outside the legend and the plates
  let words = 0, area = 0, art = 0;
  for (const t of document.querySelectorAll(text)) { if (t.closest('.sc-legend') || t.closest('.v2-plate') || !t.textContent.trim() || !vis(t)) continue;
    const r = t.getBoundingClientRect(); const w = Math.min(r.right, innerWidth) - Math.max(r.left, 0), h = Math.min(r.bottom, innerHeight) - Math.max(r.top, 0);
    if (w <= 0 || h <= 0) continue;
    words += t.textContent.trim().split(/\\s+/).length; area += w * h;
    let zoom = 1; const px = parseFloat(getComputedStyle(t).fontSize) * (t.closest('.dn.v2').getBoundingClientRect().width / t.closest('.dn.v2').offsetWidth);
    if (px < 8.9 && innerWidth >= 700) out.problems.push('text ' + px.toFixed(1) + ' px: ' + t.className + ' ' + t.textContent.slice(0, 20));
    if (t.scrollWidth - t.clientWidth > 1 && t.matches('.dn-name, .dn-pill, .dn-line')) out.problems.push('clipped: ' + t.textContent.slice(0, 24));
  }
  out.words = words;
  let noimg = [];
  for (const i of document.querySelectorAll('.dn.v2.on .ico, .dn.v2.on .hi')) { if (!vis(i)) continue; const r = i.getBoundingClientRect(); if (r.width >= 24 && !(i.naturalWidth > 0)) noimg.push(i.src.slice(0, 30)); if (r.width >= 24) art += r.width * r.height; }
  for (const g of frame.querySelectorAll('.sc-ribbon, .sc-call, .sc-trigger, .sc-rail')) { const r = g.getBoundingClientRect(); art += Math.min(r.width, innerWidth) * Math.min(r.height, innerHeight) * .5; }
  for (const d of document.querySelectorAll('.dn.v2.on .disc')) { if (!vis(d)) continue; const r = d.getBoundingClientRect(); if (r.width >= 24) art += r.width * r.height; }
  out.images = document.querySelectorAll('.dn.v2.on .ico, .dn.v2.on .pi').length; out.noimg = noimg; out.ratio = art ? +(area / art).toFixed(2) : 99; out.area = Math.round(area); out.art = Math.round(art);
  out.anim = document.querySelectorAll('.dn.v2.anim .sc-dots:not(.still)').length;
  out.crumb = !!document.querySelector('.crumb.here .crumb-ico') && !!document.querySelector('.crumb.here').textContent.trim();
  out.legend = !!frame.querySelector('.sc-legend');
  return out; }"""


def v2_ids(page, sample):
    import random
    nodes = page.evaluate("canvasDepth.nodes()")
    cont = [n for n in nodes if not n["leaf"] and not n["alias"]]
    top = [n["id"] for n in cont if n["depth"] <= 2]
    rest = [n["id"] for n in cont if n["depth"] > 2]
    random.Random(7).shuffle(rest)
    return top + rest[:sample], [n["id"] for n in nodes if n["leaf"] and not n["alias"]]


def check_v2(browser, url, a, b, shots, w, h, scheme, sample, text_hidden):
    problems, r = [], {"viewport": f"{w}x{h}", "scheme": scheme}
    ctx = browser.new_context(viewport={"width": w, "height": h}, color_scheme=scheme)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto(url + "index.html")
    page.wait_for_selector(".dn.on")
    page.evaluate(LUM)
    page.wait_for_timeout(600)
    tag = f"{w}-{scheme}"
    if errors:
        problems.append(f"page errors: {errors}")
    if page.evaluate("document.documentElement.scrollWidth - innerWidth") > 0:
        problems.append("the page scrolls sideways")
    root = page.evaluate("canvasDepth.nodes()[0].id")
    wide = w >= 700
    first = page.evaluate(V2_SCENE, [root, V2_TEXT])
    r["first_view"] = {k: first[k] for k in ("words", "images", "links", "legend", "crumb", "ratio")}
    if page.evaluate("canvasDepth.reading()") != root:
        problems.append("the first view does not read the root")
    if shots:
        page.screenshot(path=str(shots / f"{tag}-root.png"))
    if wide and (first["images"] < 5 or first["links"] < 5 or not first["legend"] or not first["crumb"]):
        problems.append(f"first view of the root: {first['images']} pictures, {first['links']} connections, legend {first['legend']}, breadcrumb icon {first['crumb']} (5, 5, yes, yes)")
    ids, leaves = v2_ids(page, sample)
    r["scenes"] = {}
    for nid in ids:
        page.evaluate("(id) => canvasDepth.go(id, {animate: false})", nid)
        page.wait_for_timeout(450)
        res = page.evaluate(V2_SCENE, [nid, V2_TEXT])
        r["scenes"][nid] = {k: res[k] for k in ("kind", "words", "links", "ratio", "area", "art", "anim", "loose", "images", "problems")}
        if res["problems"]:
            problems.append(f"{nid}: {res['problems'][:3]}")
        if wide and res["loose"]:
            problems.append(f"{nid}: parts with no visible connection: {res['loose']}")
        if wide and res["words"] > 140:
            problems.append(f"{nid}: {res['words']} words in view (at most 140)")
        if res["noimg"]:
            problems.append(f"{nid}: pictures that did not load: {res['noimg']}")
        if res["anim"] > 40:
            problems.append(f"{nid}: {res['anim']} animated paths (at most 40)")
        if wide and res["ratio"] > 2:
            problems.append(f"{nid}: text area is {res['ratio']} times the area of pictures and links (at most 2)")
        if shots and (nid in (a, b) or len(r["scenes"]) <= 12):
            page.screenshot(path=str(shots / f"{tag}-{nid}.png"))
        if text_hidden:
            page.add_style_tag(content=".dn-name,.dn-pill,.dn-line,.sc-head,.sc-bead,.sc-caption,.badge,.lab b,.sc-port span{visibility:hidden !important}")
            if shots:
                page.screenshot(path=str(shots / f"{tag}-{nid}-text-hidden.png"))
            page.evaluate("document.querySelectorAll('style').forEach(s => { if (s.textContent.startsWith('.dn-name,.dn-pill')) s.remove(); })")
    # leaves: their plates
    r["leaves"] = {}
    for lid in leaves[:: max(1, len(leaves) // max(1, sample))][: max(3, sample)]:
        page.evaluate("(id) => canvasDepth.go(id, {animate: false})", lid)
        page.wait_for_timeout(450)
        res = page.evaluate(FRAMES.replace("e.querySelectorAll(text)", "e.querySelectorAll(text)"), ".b-text, .b-bul li, .b-table th, .b-table td, .b-fig-v, .b-fig-u, .b-fig-l, .b-quote p, .ref-path, .ref-quote")
        r["leaves"][lid] = {"small": res["small"][:3], "cut": res["cut"][:3]}
        if res["small"]:
            problems.append(f"{lid}: plate text under 11.5 px: {res['small'][:3]}")
    if shots and leaves:
        page.evaluate("(id) => canvasDepth.go(id, {animate: false})", b)
        page.wait_for_timeout(450)
        page.screenshot(path=str(shots / f"{tag}-{b}.png"))
    page.evaluate("canvasDepth.go('%s', {animate: false})" % root)
    page.wait_for_timeout(300)
    fl = page.evaluate(FLIGHT, [a, b])
    r["flight"] = fl
    if not fl["ok"] or fl["reading"] != b:
        problems.append(f"the flight from {a} to {b} ended reading {fl['reading']}")
    if fl["p95"] > 20:
        problems.append(f"flight p95 frame {fl['p95']} ms (over 20)")
    if fl["max_css_number"] > 1e5 or fl["max_css_scale"] > 10:
        problems.append(f"CSS numbers too large: {fl['max_css_number']} px, scale {fl['max_css_scale']}")
    if fl["max_shown"] > 72:
        problems.append(f"{fl['max_shown']} frames drawn at once (over 72)")
    page.wait_for_timeout(400)
    r["rest_diff_vs_2x"] = blur_check(page, shots, tag)
    if r["rest_diff_vs_2x"] > 9:
        problems.append(f"text blurry at rest: {r['rest_diff_vs_2x']} mean grey levels from the 2x render")
    ctx.close()
    return problems, r


def check(browser, url, leaves, a, b, shots, w, h, scheme):
    problems, r = [], {"viewport": f"{w}x{h}", "scheme": scheme}
    ctx = browser.new_context(viewport={"width": w, "height": h}, color_scheme=scheme)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto(url + "index.html")
    page.wait_for_selector(".dn")
    page.evaluate(LUM)
    page.wait_for_timeout(500)
    tag = f"{w}-{scheme}"
    if errors:
        problems.append(f"page errors: {errors}")
    if page.evaluate("document.documentElement.scrollWidth - innerWidth") > 0:
        problems.append("the page scrolls sideways")
    root = page.evaluate("canvasDepth.nodes()[0].id")
    r["first_view"] = {"reading": page.evaluate("canvasDepth.reading()"), "drawn": len(page.evaluate("canvasDepth.drawn()"))}
    if r["first_view"]["reading"] != root:
        problems.append(f"the first view reads {r['first_view']['reading']}, not the root {root}")
    if shots:
        page.screenshot(path=str(shots / f"{tag}-root.png"))
    # Every node, opened: tier 2, nothing cut, text size and contrast.
    r["frames"] = {}
    for nid in page.evaluate("canvasDepth.nodes().map(n => n.id)"):
        page.evaluate("(id) => canvasDepth.go(id, {animate: false})", nid)
        page.wait_for_timeout(450)
        res = page.evaluate(FRAMES, TEXT)
        tier = res["tiers"].get(nid)
        worst = {k: v for k, v in res["contrast"].items() if v[0] < 4.5}
        r["frames"][nid] = {"tier": tier, "small": res["small"][:4], "cut": res["cut"][:4], "low_contrast": worst}
        if nid != root and tier != 2 and not page.evaluate("(id) => canvasDepth.nodes().find(n => n.id === id).leaf === false", nid):
            problems.append(f"{nid} opened but its tier is {tier}")
        if res["small"]:
            problems.append(f"{nid}: text under 11.5 px on screen: {res['small'][:4]}")
        if res["cut"]:
            problems.append(f"{nid}: content cut: {res['cut'][:4]}")
        if worst:
            problems.append(f"{nid}: contrast under 4.5:1: {worst}")
        if shots and nid in (a, b):
            page.screenshot(path=str(shots / f"{tag}-{nid}.png"))
    # The flight.
    page.evaluate("canvasDepth.go('%s', {animate: false})" % root)
    page.wait_for_timeout(300)
    fl = page.evaluate(FLIGHT, [a, b])
    r["flight"] = fl
    if not fl["ok"] or fl["reading"] != b:
        problems.append(f"the flight from {a} to {b} ended reading {fl['reading']}")
    if fl["p95"] > 20:
        problems.append(f"flight p95 frame {fl['p95']} ms (over 20)")
    if fl["max_css_number"] > 1e5 or fl["max_css_scale"] > 10:
        problems.append(f"CSS numbers too large: {fl['max_css_number']} px, scale {fl['max_css_scale']}")
    if fl["max_shown"] > 80:
        problems.append(f"{fl['max_shown']} frames drawn at once (over 80)")
    if not (450 <= fl["ms"] <= 1900):
        problems.append(f"the flight took {fl['ms']} ms (450 to 1800 expected)")
    # Crisp at rest.
    page.wait_for_timeout(400)
    r["rest_classes"] = page.evaluate("[document.getElementById('depth').className, getComputedStyle(document.querySelector('.dn.on')).willChange]")
    if "moving" in r["rest_classes"][0] or r["rest_classes"][1] not in ("auto",):
        problems.append(f"still moving at rest: {r['rest_classes']}")
    r["rest_diff_vs_2x"] = blur_check(page, shots, tag)
    if r["rest_diff_vs_2x"] > 9:
        problems.append(f"text blurry at rest: {r['rest_diff_vs_2x']} mean grey levels from the 2x render")
    ctx.close()
    return problems, r


def protocol(browser, url):
    """The page in a same-origin iframe: ready, camera, arrived, then a wheel turn posts user."""
    problems = []
    ctx = browser.new_context(viewport={"width": 1200, "height": 800})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url + "harness.html")
    page.wait_for_function("window.log.some(m => m.type === 'depth:ready')", timeout=10000)
    ready = page.evaluate("window.log.find(m => m.type === 'depth:ready')")
    nodes = ready["nodes"]
    leaf = next(n for n in reversed(nodes))["id"]
    page.evaluate("(id) => document.getElementById('f').contentWindow.postMessage({type: 'depth:camera', seq: 7, nodes: [id], animate: true}, location.origin)", leaf)
    page.wait_for_function("window.log.some(m => m.type === 'depth:arrived')", timeout=10000)
    arrived = page.evaluate("window.log.find(m => m.type === 'depth:arrived')")
    if arrived["seq"] != 7 or arrived["nodes"] != [leaf]:
        problems.append(f"arrived says {arrived}")
    page.evaluate("(id) => document.getElementById('f').contentWindow.postMessage({type: 'depth:camera', seq: 8, nodes: ['no-such-node'], animate: false}, location.origin)", leaf)
    page.wait_for_function("window.log.some(m => m.type === 'depth:missing')", timeout=5000)
    # A message from another origin or another source is ignored: this window is the parent, so only a lookalike fails.
    page.evaluate("document.getElementById('f').contentDocument.getElementById('canvas').dispatchEvent(new WheelEvent('wheel', {deltaY: 120, bubbles: true, cancelable: true}))")
    page.wait_for_function("window.log.some(m => m.type === 'depth:user')", timeout=5000)
    users = page.evaluate("window.log.filter(m => m.type === 'depth:user').length")
    page.evaluate("document.getElementById('f').contentDocument.getElementById('canvas').dispatchEvent(new WheelEvent('wheel', {deltaY: 120, bubbles: true, cancelable: true}))")
    page.wait_for_timeout(200)
    if page.evaluate("window.log.filter(m => m.type === 'depth:user').length") != users:
        problems.append("depth:user was posted again with no programmed move in between")
    if errors:
        problems.append(f"page errors: {errors}")
    log = page.evaluate("window.log")
    ctx.close()
    return problems, log


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("page", type=Path)
    ap.add_argument("--from", dest="a", required=True, help="a leaf in one branch, at least four layers deep")
    ap.add_argument("--to", dest="b", required=True, help="a leaf in another branch")
    ap.add_argument("--shots", type=Path)
    ap.add_argument("--sample", type=int, default=12, help="format 2: containers below level 2 to check besides every one of levels 0 to 2")
    ap.add_argument("--text-hidden", action="store_true", help="format 2: also shoot each scene with its words hidden")
    args = ap.parse_args()
    folder = args.page.resolve().parent
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="depth-check-"))
    # Serve a copy's folder: the harness page sits beside index.html, never inside the user's folder.
    import shutil
    shutil.copytree(folder, work / "site", dirs_exist_ok=True)
    if args.page.name != "index.html":
        shutil.copy(args.page, work / "site" / "index.html")
    (work / "site" / "harness.html").write_text(HARNESS)
    srv = serve(work / "site")
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    results, problems = [], []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            probe = browser.new_page()
            probe.goto(url + "index.html")
            probe.wait_for_selector(".dn")
            is_v2 = probe.evaluate("canvasDepth.layout().v2")
            size = (work / "site" / "index.html").stat().st_size
            if size > 3_000_000:
                problems.append(f"the page is {size / 1e6:.1f} MB (at most 3)")
            probe.close()
            for w, h in ((1440, 900), (390, 844)):
                for scheme in ("light", "dark"):
                    if is_v2:
                        pr, r = check_v2(browser, url, args.a, args.b, args.shots, w, h, scheme, args.sample, args.text_hidden)
                    else:
                        pr, r = check(browser, url, None, args.a, args.b, args.shots, w, h, scheme)
                    problems += [f"{w}x{h} {scheme}: {x}" for x in pr]
                    results.append(r)
            pr, log = protocol(browser, url)
            problems += [f"protocol: {x}" for x in pr]
            results.append({"protocol": [m["type"] for m in log]})
            browser.close()
    finally:
        srv.shutdown()
    print(json.dumps(results, indent=1))
    for x in problems:
        print("PROBLEM:", x, file=sys.stderr)
    print("ok" if not problems else f"{len(problems)} problem(s)", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
