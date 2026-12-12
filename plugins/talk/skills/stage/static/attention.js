// The attention layer: what the voice does to bring a part of a board into view, on every board whose parts the stage
// can find (a depth board's nodes, a screen's parts, a map's boxes, a flowchart's nodes, a sequence's steps, a table's
// rows, code lines). One layer per view, over the board's box, redrawn on every animation frame while the board is in
// front, so it rides a camera flight, a resize and a theme change.
//
// A frame of the board's scene may carry `att` (talk.py compiles it from the tags):
//   {spot: [keys], label?: {t, s}}   each part ringed with a pulse, the rest dimmed; with a label, a balloon beside the
//                                    first part joined to it by a dashed curve, placed where it hides the fewest parts
//   {trace: [keys]}                  a light runs part to part, edge to edge; each part rings as the light reaches it
//   {ask: {key, name, q, hint}}      a banner asks the person to find a part; the next tap on a part answers it: the
//                                    right one turns green and posts stage:found, a wrong one says so, the hint shows
//                                    after two wrong taps; Give up posts stage:gaveup
// Keys are the board's own (`node:ID` on a depth board, `part:p3` on a screen, `box:x` on a map, `row#2`, `line:14`).
//
// Around the board the layer keeps the person's score: a tick on every part seen (lit by the voice in any frame up to
// the one shown, opened by the person, or found by them), and in the board's header "N of M parts seen here",
// "Deepest level L of D" (depth boards) and "N of K found" (asks). On a depth board a row of the camera's stops sits
// at the board's foot; a click flies back there, which is the person taking the camera.
//
// What the voice lit is worked out from the frames alone, so a seek, a step back or a replay draws the same picture as
// playing straight through (the stage's rule 5). What the person did (found, gave up, opened) is kept per view.
import { w as wd } from "./words.js";

const NS = "http://www.w3.org/2000/svg";
const PAD = 10;                         // the ring stands this far off its part
const TRACE_MS = (n) => 2600 + 500 * n;
const GROW_MS = 2600;
const reduced = () => typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
const now = () => (typeof performance !== "undefined" ? performance.now() : Date.now());
const NOT_PARTS = /^(edge:|mode:|cell#|old:|route:)/;   // keys that are not a part a person looks at
let uid = 0;

export function hasAttention(scene) {
  return !!scene && Array.isArray(scene.frames) && scene.frames.some((f) => f && f.att);
}

function stateOf(v) {
  return v.att || (v.att = {
    userSeen: new Set(), found: new Map(), tries: new Map(), gaveUp: new Set(), shownHint: new Set(),
    layer: null, hud: null, raf: 0, trace: null, grow: null, flash: null, cur: null, n: null, scene: null, box: null,
    env: null, wired: new WeakSet(), down: null, seenVoice: new Set(), stops: [], balloonSide: "",
  });
}

const clampN = (scene, n) => Math.max(0, Math.min(n, scene.frames.length - 1));
const isDepth = (box) => !!box && box.classList.contains("depthb");
const isScreen = (box) => !!box && box.classList.contains("screenb");
const attSame = (a, b) => JSON.stringify(a || null) === JSON.stringify(b || null);

// ---- What the voice has lit, from the frames alone --------------------------------------------------------------
function voiceSeen(scene, n) {
  const out = new Set();
  const last = Math.min(n, scene.rest - 1);
  for (let i = 1; i <= last; i++) {
    const f = scene.frames[i] || {}, a = f.att || {};
    const hidden = a.ask ? a.ask.key : null;   // the answer to a question is never ticked for the person
    for (const k of f.focus || []) if (k !== hidden) out.add(k);
    for (const k of a.spot || []) out.add(k);
    for (const k of a.trace || []) out.add(k);
  }
  return out;
}
function cameraStops(scene, n) {
  // a frame with no att whose focus names nodes is a camera move (a go); a spot or trace lights nodes where they are
  const out = [];
  const last = Math.min(n, scene.rest - 1);
  for (let i = 1; i <= last; i++) {
    const f = scene.frames[i];
    if (f.att && !f.att.go) continue;
    const ids = ((f.att && f.att.go) || f.focus || []).filter((k) => k.startsWith("node:")).map((k) => k.slice(5));
    if (!ids.length) continue;
    const key = ids.join("+");
    if (!out.length || out[out.length - 1].key !== key) out.push({ key, ids, n: i });
  }
  return out;
}

// The answer to a find is never lit by the board itself: it leaves the frame's focus (and what is said) before the
// board sees it, so only the attention layer knows it.
export function hideAnswers(scene) {
  if (!scene || !Array.isArray(scene.frames)) return scene;
  for (const f of scene.frames) {
    const k = f && f.att && f.att.ask && f.att.ask.key;
    if (!k) continue;
    if (Array.isArray(f.focus)) f.focus = f.focus.filter((x) => x !== k);
    if (Array.isArray(f.cur)) f.cur = f.cur.filter((x) => x !== k);
  }
  return scene;
}

// Whether every part a frame names is drawn and inside the depth frame: then a spot or trace needs no camera move.
export function depthInView(v, ids) {
  const fr = v.depth && v.depth.frame && v.depth.frame.getBoundingClientRect();
  if (!fr || !ids.length) return false;
  return ids.every((id) => {
    const r = depthRect(v, id);
    return r && r.w >= 24 && r.x >= fr.left && r.y >= fr.top && r.x + r.w <= fr.left + fr.width && r.y + r.h <= fr.top + fr.height;
  });
}

// ---- Finding a key's box on the page, in client coordinates ------------------------------------------------------
function depthDoc(v) {
  try { return v.depth && v.depth.frame && v.depth.frame.contentDocument; } catch { return null; }
}
function depthApi(v) {
  try { return v.depth && v.depth.frame && v.depth.frame.contentWindow && v.depth.frame.contentWindow.canvasDepth; } catch { return null; }
}
function rectOfEl(el) {
  if (!el || !el.getBoundingClientRect) return null;
  const r = el.getBoundingClientRect();
  return r && r.width > 1 && r.height > 1 ? { x: r.left, y: r.top, w: r.width, h: r.height } : null;
}
function union(rs) {
  rs = rs.filter(Boolean);
  if (!rs.length) return null;
  const x = Math.min(...rs.map((r) => r.x)), y = Math.min(...rs.map((r) => r.y));
  const r = Math.max(...rs.map((r) => r.x + r.w)), b = Math.max(...rs.map((r) => r.y + r.h));
  return { x, y, w: r - x, h: b - y };
}
function depthRect(v, id) {
  const doc = depthDoc(v);
  if (!doc) return null;
  const el = doc.querySelector(`.dn[data-id="${CSS.escape(id)}"]`);
  if (!el) {   // a region of a screen inside the picture: LEAF/PART
    const reg = id.includes("/") && doc.querySelector(`.dn-region-part[data-id="${CSS.escape(id)}"]`);
    return reg ? rectOfEl(reg) : null;
  }
  const card = el.querySelector(":scope > .v2-card");
  let r = null;
  if (card) {
    const op = +(doc.defaultView ? doc.defaultView.getComputedStyle(card).opacity : 1);
    if (op > 0.3) r = rectOfEl(card);
  }
  r = r || rectOfEl(el);
  if (!r) return null;
  const f = v.depth.frame.getBoundingClientRect();
  return { x: r.x + f.left, y: r.y + f.top, w: r.w, h: r.h };
}
function screenRect(box, id) {
  const sb = box._sb, S = window.Spotlight;
  if (!sb || !S) return null;
  const p = sb.parts.find((q) => q.st.id === id);
  if (!p || p.si !== sb.screen) return null;
  const s = sb.src.screens[sb.screen], frame = box.querySelector(".sb-frame"), crop = frame && frame.querySelector(".sb-crop");
  if (!frame) return null;
  const base = (crop || frame).getBoundingClientRect();
  const rs = crop ? S.boxRects(crop, s.w, s.h, p.st.boxes) : S.focusRects(frame, p.st.focus);
  return union(rs.map((r) => ({ x: r.x + base.left, y: r.y + base.top, w: r.w, h: r.h })));
}
function rectOf(v, box, key) {
  if (!key) return null;
  if (isDepth(box)) return key.startsWith("node:") ? depthRect(v, key.slice(5)) : null;
  if (isScreen(box) && key.startsWith("part:")) {
    const r = screenRect(box, key.slice(5));
    if (r) return r;
  }
  const els = box.querySelectorAll(`[data-key="${CSS.escape(key)}"]`);
  return union([...els].map(rectOfEl));
}
function partKeys(v, box) {
  if (isDepth(box)) {
    const doc = depthDoc(v);
    return doc ? [...doc.querySelectorAll(".dn[data-id]")].map((e) => "node:" + e.dataset.id) : [];
  }
  if (isScreen(box) && box._sb) return box._sb.parts.filter((p) => p.si === box._sb.screen).map((p) => "part:" + p.st.id);
  return [...new Set([...box.querySelectorAll("[data-key]")].map((e) => e.dataset.key))].filter((k) => !NOT_PARTS.test(k));
}
function nameOf(v, box, key, el) {
  if (key.startsWith("node:")) {
    const api = depthApi(v), n = api && api.nodes().find((x) => x.id === key.slice(5));
    if (n) return n.title;
  }
  if (isScreen(box) && key.startsWith("part:") && box._sb) {
    const p = box._sb.parts.find((q) => q.st.id === key.slice(5));
    if (p) return String(p.st.title || key).replace(/<[^>]*>/g, "");
  }
  const t = el && el.textContent ? el.textContent.replace(/\s+/g, " ").trim() : "";
  return t ? t.slice(0, 48) : key.replace(/^[a-z]+[:#]/, "");
}

// ---- The layer ---------------------------------------------------------------------------------------------------
function svgEl(name, attrs, parent) {
  const e = document.createElementNS(NS, name);
  for (const [k, val] of Object.entries(attrs || {})) e.setAttribute(k, val);
  if (parent) parent.append(e);
  return e;
}
function ensureLayer(v, s) {
  if (s.layer && s.layer.isConnected) return s.layer;
  const id = "attm" + ++uid;
  const L = document.createElement("div");
  L.className = "att-layer";
  L.setAttribute("aria-hidden", "true");
  L.innerHTML = `<svg class="att-fx"><defs><mask id="${id}"><rect class="att-mfull" x="0" y="0" width="100%" height="100%" fill="#fff"/><g class="att-holes"></g></mask></defs>` +
    `<rect class="att-dim" x="0" y="0" width="100%" height="100%" mask="url(#${id})" opacity="0"/><g class="att-rings"></g><g class="att-traces"><path class="att-trail"/><circle class="att-comet" r="0"/></g><g class="att-conns"></g></svg>` +
    `<div class="att-ticks"></div><div class="att-balloon"><div class="att-bt"></div><div class="att-bs"></div></div>` +
    `<div class="att-quest" hidden><div class="att-qic"><svg viewBox="0 0 24 24"><path d="M12 2l3 6.5 7 .9-5.1 4.8 1.3 7L12 17.8 5.8 21.2l1.3-7L2 9.4l7-.9z"/></svg></div>` +
    `<div class="att-qtx"><div class="att-qk"></div><div class="att-qt"></div><div class="att-qn"></div></div>` +
    `<button type="button" class="att-hint"></button><button type="button" class="att-giveup"></button></div>` +
    `<div class="att-path" hidden></div>`;
  L.querySelector(".att-hint").addEventListener("click", () => { const a = s.cur && s.cur.ask; if (a) { s.shownHint.add(a.key); draw(v, s); } });
  L.querySelector(".att-giveup").addEventListener("click", () => {
    const a = s.cur && s.cur.ask;
    if (!a || s.found.has(a.key) || s.gaveUp.has(a.key)) return;
    s.gaveUp.add(a.key);
    s.env.post({ type: "stage:gaveup", view: v.body.name, q: a.q || "" });
    draw(v, s);
  });
  v.pane.append(L);
  s.layer = L;
  return L;
}
function ensureHud(v, s) {
  const row = v.pane.querySelector(".phead .prow");
  if (!row) return null;
  if (s.hud && s.hud.isConnected && s.hud.parentNode === row) return s.hud;
  const h = document.createElement("span");
  h.className = "att-hud";
  h.innerHTML = `<span class="att-chip att-seen"><b></b><i class="att-meter"><i></i></i></span><span class="att-chip att-deep" hidden></span><span class="att-chip att-found" hidden></span>`;
  row.insertBefore(h, row.querySelector(".pbtns"));
  s.hud = h;
  return h;
}
function teardown(v) {
  const s = v.att;
  if (!s) return;
  if (s.raf) cancelAnimationFrame(s.raf);
  s.raf = 0;
  if (s.layer) s.layer.remove();
  if (s.hud) s.hud.remove();
  s.layer = s.hud = null;
}

// ---- Painting a frame ---------------------------------------------------------------------------------------------
// Called by the stage each time a board shows a frame (paintFrame). `env`: {post(msg), takeCamera(ids)}.
export function paintAttention(v, box, scene, n, forward, env) {
  const depth = isDepth(box);
  const stops = depth && scene ? cameraStops(scene, n) : [];
  if (!box || !scene || !scene.frames || !(hasAttention(scene) || (depth && scene.frames.some((f) => (f.focus || []).some((k) => k.startsWith("node:")))))) {
    teardown(v);
    return;
  }
  const s = stateOf(v);
  s.box = box; s.scene = scene; s.env = env;
  const f = scene.frames[clampN(scene, n)];
  const att = n > 0 && n < scene.rest ? f.att || null : null;
  const changed = !attSame(att, s.cur) || s.n !== n;
  if (att && att.trace && att.trace.length > 1) {
    if (changed) s.trace = { keys: att.trace, t0: forward && !reduced() ? now() : -Infinity, ms: TRACE_MS(att.trace.length) };
  } else s.trace = null;
  if (changed) s.flash = null;
  s.cur = att; s.n = n;
  s.seenVoice = voiceSeen(scene, n);
  s.stops = stops;
  ensureLayer(v, s);
  ensureHud(v, s);
  wireTaps(v, s, box);
  schedule(v, s);
}

// A depth board shown again with more parts: the new ones are lit for a beat as they grow in.
export function growDepth(v, ids) {
  const s = v.att;
  if (!s || !ids || !ids.length) return;
  s.grow = { keys: ids.map((i) => "node:" + i), until: now() + GROW_MS };
  schedule(v, s);
}

// The parts the person has seen, for the stage's own checks and the tests.
export function seenKeys(v) {
  const s = v.att;
  if (!s) return [];
  return [...new Set([...s.seenVoice, ...s.userSeen, ...s.found.keys(), ...s.gaveUp])];
}

function schedule(v, s) {
  if (s.raf) return;
  s.raf = requestAnimationFrame(() => tick(v, s));
}
function tick(v, s) {
  s.raf = 0;
  if (!s.layer || !s.layer.isConnected) return;
  if (v.pane.hidden) return;   // the stage paints again when the board comes back to the front
  draw(v, s);
  schedule(v, s);
}

// ---- Drawing ------------------------------------------------------------------------------------------------------
function rel(r, L) { return r && { x: r.x - L.left, y: r.y - L.top, w: r.w, h: r.h, cx: r.x - L.left + r.w / 2, cy: r.y - L.top + r.h / 2 }; }

function draw(v, s) {
  const box = s.box, L = s.layer;
  if (!box || !L) return;
  const pr = v.pane.getBoundingClientRect(), br = box.getBoundingClientRect();
  L.style.left = br.left - pr.left + "px"; L.style.top = br.top - pr.top + "px";
  L.style.width = br.width + "px"; L.style.height = br.height + "px";
  const LR = { left: br.left, top: br.top }, W = br.width, H = br.height;
  const at = (key) => rel(rectOf(v, box, key), LR);
  const att = s.cur || {};
  const t = now();

  // the person's own reading of a depth board counts as seen
  const api = isDepth(box) ? depthApi(v) : null;
  if (api) { try { const rd = api.reading(); if (rd) s.userSeen.add("node:" + rd); } catch {} }

  // what is ringed, and whether the rest is dimmed
  const rings = [];   // {key, tone}
  let dim = false;
  if (att.spot) { for (const k of att.spot) rings.push({ key: k, tone: "" }); dim = true; }
  if (s.trace) {
    const tr = s.trace, f = Math.max(0, Math.min(1, (t - tr.t0) / tr.ms));
    const reach = f >= 1 ? tr.keys.length - 1 : Math.floor(f * (tr.keys.length - 1) + 0.02);
    for (let i = 0; i <= reach; i++) rings.push({ key: tr.keys[i], tone: "" });
    dim = true;
  }
  if (att.ask) {
    const k = att.ask.key;
    if (s.found.has(k) || s.gaveUp.has(k)) rings.push({ key: k, tone: "good" });
  }
  if (s.flash && s.flash.until > t) rings.push({ key: s.flash.key, tone: "bad" });
  if (s.grow && s.grow.until > t) for (const k of s.grow.keys) rings.push({ key: k, tone: "grow" });
  else s.grow = null;

  const svg = L.querySelector(".att-fx"), holes = svg.querySelector(".att-holes"), ringG = svg.querySelector(".att-rings"), conns = svg.querySelector(".att-conns");
  holes.replaceChildren(); ringG.replaceChildren(); conns.replaceChildren();
  let anyHole = false;
  const boxes = new Map();
  for (const r of rings) {
    const b = boxes.get(r.key) || at(r.key);
    if (!b) continue;
    boxes.set(r.key, b);
    const rad = Math.min(20, b.h / 3 + PAD);
    const geo = { x: b.x - PAD, y: b.y - PAD, width: b.w + 2 * PAD, height: b.h + 2 * PAD, rx: rad };
    if (dim && r.tone !== "grow") { svgEl("rect", { ...geo, fill: "#000" }, holes); anyHole = true; }
    svgEl("rect", { ...geo, class: "att-ring" + (r.tone ? " att-" + r.tone : ""), "data-key": r.key }, ringG);
    if (!reduced()) svgEl("rect", { ...geo, class: "att-pulse" + (r.tone ? " att-" + r.tone : "") }, ringG);
  }
  svg.querySelector(".att-dim").setAttribute("opacity", dim && anyHole ? "1" : "0");

  drawTrace(s, svg, at, t);
  drawBalloon(v, s, L, att, at, W, H, conns);
  drawTicks(v, s, L, at, W);
  drawQuest(s, L, att);
  drawHud(v, s, box, api);
  drawPath(v, s, L, api);
}

// a cubic from part to part, leaving one edge and entering the facing one
function legs(pts) {
  const out = [];
  for (let i = 1; i < pts.length; i++) {
    const a = pts[i - 1], b = pts[i];
    let p0, p3, c1, c2;
    if (b.x >= a.x + a.w - 4) { p0 = [a.x + a.w + PAD, a.cy]; p3 = [b.x - PAD, b.cy]; const m = (p0[0] + p3[0]) / 2; c1 = [m, p0[1]]; c2 = [m, p3[1]]; }
    else if (b.x + b.w <= a.x + 4) { p0 = [a.x - PAD, a.cy]; p3 = [b.x + b.w + PAD, b.cy]; const m = (p0[0] + p3[0]) / 2; c1 = [m, p0[1]]; c2 = [m, p3[1]]; }
    else if (b.cy > a.cy) { p0 = [a.cx, a.y + a.h + PAD]; p3 = [b.cx, b.y - PAD]; const m = (p0[1] + p3[1]) / 2; c1 = [p0[0], m]; c2 = [p3[0], m]; }
    else { p0 = [a.cx, a.y - PAD]; p3 = [b.cx, b.y + b.h + PAD]; const m = (p0[1] + p3[1]) / 2; c1 = [p0[0], m]; c2 = [p3[0], m]; }
    out.push([p0, c1, c2, p3]);
  }
  return out;
}
const bez = ([p0, p1, p2, p3], u) => { const m = 1 - u; return [0, 1].map((i) => m * m * m * p0[i] + 3 * m * m * u * p1[i] + 3 * m * u * u * p2[i] + u * u * u * p3[i]); };
function legLen(leg) { let L = 0, p = leg[0]; for (let i = 1; i <= 16; i++) { const q = bez(leg, i / 16); L += Math.hypot(q[0] - p[0], q[1] - p[1]); p = q; } return L; }

function drawTrace(s, svg, at, t) {
  const trail = svg.querySelector(".att-trail"), comet = svg.querySelector(".att-comet");
  const tr = s.trace;
  const pts = tr ? tr.keys.map(at) : [];
  if (!tr || pts.some((p) => !p)) { trail.setAttribute("d", ""); comet.setAttribute("r", "0"); return; }
  const ls = legs(pts), lens = ls.map(legLen), total = lens.reduce((a, b) => a + b, 0) || 1;
  trail.setAttribute("d", ls.map(([p0, c1, c2, p3]) => `M${p0[0]},${p0[1]} C${c1[0]},${c1[1]} ${c2[0]},${c2[1]} ${p3[0]},${p3[1]}`).join(" "));
  const f = Math.max(0, Math.min(1, (t - tr.t0) / tr.ms));
  trail.style.strokeDasharray = `${total} ${total}`;
  trail.style.strokeDashoffset = String(total * (1 - f));
  if (f >= 1) { comet.setAttribute("r", "0"); return; }
  let d = f * total, i = 0;
  while (i < ls.length - 1 && d > lens[i]) { d -= lens[i]; i++; }
  const p = bez(ls[i], lens[i] ? Math.min(1, d / lens[i]) : 1);
  comet.setAttribute("cx", p[0]); comet.setAttribute("cy", p[1]); comet.setAttribute("r", "8");
}

function drawBalloon(v, s, L, att, at, W, H, conns) {
  const bl = L.querySelector(".att-balloon");
  const label = att.label && att.spot && att.spot.length ? att.label : null;
  bl.querySelector(".att-bt").textContent = label ? label.t || "" : "";
  const bs = bl.querySelector(".att-bs"); bs.textContent = label ? label.s || "" : ""; bs.hidden = !(label && label.s);
  const b = label ? at(att.spot[0]) : null;   // drawn only beside a part it can find
  if (!b) { bl.classList.remove("on"); return; }
  bl.classList.add("on");
  const bw = Math.min(300, Math.max(160, W - 32)), bh = bl.offsetHeight || 90, gap = 56;
  bl.style.width = bw + "px";
  const spotted = new Set(att.spot);
  const others = partKeys(v, s.box).filter((k) => !spotted.has(k)).map(at).filter((o) => o && o.w < W * 0.5);
  const cy = (y) => Math.max(16, Math.min(H - bh - 16, y)), cx = (x) => Math.max(16, Math.min(W - bw - 16, x));
  const cands = [
    { side: "r", left: b.x + b.w + gap, top: cy(b.cy - bh / 2) },
    { side: "l", left: b.x - gap - bw, top: cy(b.cy - bh / 2) },
    { side: "b", left: cx(b.cx - bw / 2), top: b.y + b.h + gap },
    { side: "t", left: cx(b.cx - bw / 2), top: b.y - gap - bh },
  ].filter((c) => c.left >= 8 && c.left + bw <= W - 8 && c.top >= 8 && c.top + bh <= H - 8);
  const hides = (c) => others.reduce((a, o) => a + Math.max(0, Math.min(c.left + bw, o.x + o.w) - Math.max(c.left, o.x)) * Math.max(0, Math.min(c.top + bh, o.y + o.h) - Math.max(c.top, o.y)), 0);
  for (const c of cands) c.cost = hides(c) + (c.side === s.balloonSide ? 0 : 1500);
  cands.sort((a, c) => a.cost - c.cost);
  const p = cands[0] || { side: "b", left: cx(b.cx - bw / 2), top: cy(b.y + b.h + gap) };
  s.balloonSide = p.side;
  bl.style.left = p.left + "px"; bl.style.top = p.top + "px";
  const x1 = p.side === "r" ? b.x + b.w + PAD : p.side === "l" ? b.x - PAD : b.cx;
  const y1 = p.side === "b" ? b.y + b.h + PAD : p.side === "t" ? b.y - PAD : b.cy;
  const x2 = p.side === "r" ? p.left : p.side === "l" ? p.left + bw : p.left + bw / 2;
  const y2 = p.side === "b" ? p.top : p.side === "t" ? p.top + bh : p.top + 26;
  const d = p.side === "b" || p.side === "t" ? `M${x1},${y1} C${x1},${(y1 + y2) / 2} ${x2},${(y1 + y2) / 2} ${x2},${y2}`
    : `M${x1},${y1} C${(x1 + x2) / 2},${y1} ${(x1 + x2) / 2},${y2} ${x2},${y2}`;
  svgEl("path", { d, class: "att-conn" }, conns);
}

const CHECK = '<svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
function drawTicks(v, s, L, at, W) {
  const holder = L.querySelector(".att-ticks");
  const keys = seenKeys(v).filter((k) => !NOT_PARTS.test(k));
  const have = new Map([...holder.children].map((e) => [e.dataset.key, e]));
  for (const k of keys) {
    let e = have.get(k);
    if (!e) { e = document.createElement("i"); e.className = "att-tick att-new"; e.dataset.key = k; e.innerHTML = CHECK; holder.append(e); }
    have.delete(k);
    const b = at(k);
    const show = !!b && b.w >= 30 && b.w <= W * 0.4;
    e.classList.toggle("on", show);
    if (show) { e.style.left = b.x + b.w - 4 + "px"; e.style.top = b.y + 4 + "px"; }
  }
  for (const e of have.values()) e.remove();   // a step back: what the voice had not lit yet loses its tick
}

function drawQuest(s, L, att) {
  const q = L.querySelector(".att-quest"), a = att.ask;
  const open = !!a && !s.found.has(a.key) && !s.gaveUp.has(a.key);
  q.hidden = !open;
  if (!open) return;
  q.querySelector(".att-qk").textContent = wd("att.yourturn");
  q.querySelector(".att-qt").textContent = a.q || "";
  const hint = (s.tries.get(a.key) || 0) >= 2 || s.shownHint.has(a.key);
  q.querySelector(".att-qn").textContent = hint && a.hint ? a.hint : wd("att.tap");
  const hb = q.querySelector(".att-hint");
  hb.textContent = wd("att.hint"); hb.hidden = !a.hint || hint;
  q.querySelector(".att-giveup").textContent = wd("att.giveup");
}

function setText(el, text) { if (el.textContent !== text) el.textContent = text; }
function drawHud(v, s, box, api) {
  const h = ensureHud(v, s);
  if (!h) return;
  const seen = new Set(seenKeys(v));
  // the parts in view: on a depth board the children of the frame the camera reads, elsewhere the board's parts
  let here = [];
  if (api) {
    try {
      const nodes = api.nodes(), rd = api.reading();
      let n = nodes.find((x) => x.id === rd) || nodes.find((x) => !x.parent);
      if (n && n.leaf && n.parent) n = nodes.find((x) => x.id === n.parent);
      here = n ? nodes.filter((x) => x.parent === n.id).map((x) => "node:" + x.id) : [];
      const deep = h.querySelector(".att-deep");
      const D = Math.max(1, ...nodes.map((x) => x.depth + 1));
      const depthOf = new Map(nodes.map((x) => [x.id, x.depth + 1]));
      let L = 1;
      for (const k of seen) if (k.startsWith("node:")) L = Math.max(L, depthOf.get(k.slice(5)) || 1);
      deep.hidden = false;
      setText(deep, wd("att.deep", { l: L, d: D }));
    } catch { here = []; }
  } else {
    here = partKeys(v, box);
    h.querySelector(".att-deep").hidden = true;
  }
  const got = here.filter((k) => seen.has(k)).length;
  setText(h.querySelector(".att-seen b"), wd("att.seen", { n: got, m: here.length }));
  h.querySelector(".att-meter > i").style.width = (here.length ? (100 * got) / here.length : 0) + "%";
  h.querySelector(".att-seen").hidden = !here.length;
  const asks = [...new Set(s.scene.frames.filter((f) => f.att && f.att.ask).map((f) => f.att.ask.key))];
  const fc = h.querySelector(".att-found");
  fc.hidden = !asks.length;
  if (asks.length) setText(fc, wd("att.found", { n: asks.filter((k) => s.found.has(k)).length, k: asks.length }));
}

function drawPath(v, s, L, api) {
  const row = L.querySelector(".att-path");
  if (!api || !s.stops.length) { row.hidden = true; return; }
  row.hidden = false;
  const key = s.stops.map((x) => x.key).join("|");
  if (row.dataset.stops === key) return;
  row.dataset.stops = key;
  let nodes = [];
  try { nodes = api.nodes(); } catch {}
  const title = (id) => (nodes.find((x) => x.id === id) || {}).title || id;
  row.replaceChildren();
  s.stops.forEach((st, i) => {
    if (i) { const sep = document.createElement("span"); sep.className = "att-sep"; sep.textContent = "›"; row.append(sep); }
    const b = document.createElement("button");
    b.type = "button"; b.className = "att-stop" + (i === s.stops.length - 1 ? " cur" : "");
    b.textContent = title(st.ids[0]) + (st.ids.length > 1 ? ` +${st.ids.length - 1}` : "");
    b.addEventListener("click", () => s.env.takeCamera(st.ids));
    row.append(b);
  });
  row.scrollLeft = row.scrollWidth;
}

// ---- The person's tap during a question --------------------------------------------------------------------------
function toast(s, L, text, b, bad) {
  const e = document.createElement("div");
  e.className = "att-toast" + (bad ? " bad" : "");
  e.textContent = text;
  e.style.left = (b ? b.cx : L.clientWidth / 2) + "px";
  e.style.top = (b ? b.y - 12 : 40) + "px";
  L.append(e);
  setTimeout(() => e.remove(), 1500);
}
function keyAt(v, s, box, e, inDepth) {
  const t = e.target;
  if (inDepth) {
    const el = t && t.closest && (t.closest(".dn-region-part[data-id]") || t.closest(".dn[data-id]"));
    return el ? { key: "node:" + el.dataset.id, el } : null;
  }
  if (isScreen(box) && box._sb && t && t.closest && t.closest(".sb-frame")) {
    for (const p of box._sb.parts.filter((q) => q.si === box._sb.screen)) {
      const r = screenRect(box, p.st.id);
      if (r && e.clientX >= r.x && e.clientX <= r.x + r.w && e.clientY >= r.y && e.clientY <= r.y + r.h) return { key: "part:" + p.st.id, el: null };
    }
    return null;
  }
  const el = t && t.closest && t.closest("[data-key]");
  if (!el || !box.contains(el) || NOT_PARTS.test(el.dataset.key)) return null;
  return { key: el.dataset.key, el };
}
export function tapAttention(v, e, inDepth) {
  const s = v.att;
  const a = s && s.cur && s.cur.ask;
  if (!a || s.found.has(a.key) || s.gaveUp.has(a.key)) return false;
  const hit = keyAt(v, s, s.box, e, inDepth);
  if (!hit) return false;
  if (e.preventDefault) e.preventDefault();
  if (e.stopImmediatePropagation) e.stopImmediatePropagation(); else if (e.stopPropagation) e.stopPropagation();
  const LR = s.box.getBoundingClientRect(), b = rel(rectOf(v, s.box, hit.key), { left: LR.left, top: LR.top });
  const tries = (s.tries.get(a.key) || 0) + 1;
  s.tries.set(a.key, tries);
  if (hit.key === a.key) {
    s.found.set(a.key, tries);
    toast(s, s.layer, wd("att.gotit"), b, false);
    s.env.post({ type: "stage:found", view: v.body.name, key: a.key, name: a.name || nameOf(v, s.box, a.key, hit.el), tries });
  } else {
    s.flash = { key: hit.key, until: now() + 900 };
    toast(s, s.layer, wd("att.notit", { name: nameOf(v, s.box, hit.key, hit.el) }), b, true);
  }
  draw(v, s);
  return true;
}
function wireTaps(v, s, box) {
  const wire = (target, inDepth) => {
    if (!target || s.wired.has(target)) return;
    s.wired.add(target);
    target.addEventListener("pointerdown", (e) => { s.down = { x: e.clientX, y: e.clientY }; }, true);
    target.addEventListener("click", (e) => {
      const d = s.down; s.down = null;
      if (d && Math.hypot((e.clientX || 0) - d.x, (e.clientY || 0) - d.y) > 6) return;   // the end of a drag, not a tap
      tapAttention(v, e, inDepth);
    }, true);
  };
  wire(box, false);
  if (isDepth(box)) {
    const doc = depthDoc(v);
    if (doc) wire(doc, true);
    else if (v.depth && v.depth.frame && !s.wired.has(v.depth.frame)) {
      s.wired.add(v.depth.frame);
      v.depth.frame.addEventListener("load", () => wireTaps(v, s, box));
    }
  }
}
