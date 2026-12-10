"""canvas-depth-math.js, format 2 (scenes), under node: scales, faces, culling, flights and precision on invented documents."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from webcompanion.canvas import depth
from .helpers import jsd, needs_node

pytestmark = needs_node

FIX = Path(__file__).parent / "fixtures" / "scene-mini.json"


@pytest.fixture(scope="module")
def prepared(tmp_path_factory):
    p = tmp_path_factory.mktemp("v2") / "prepared.json"
    p.write_text(json.dumps(depth.prepare(json.loads(FIX.read_text())["depth"])))
    return str(p)


def seed(path: str) -> str:
    return f"""
const D = JSON.parse(require('fs').readFileSync({json.dumps(path)}, 'utf8'));
const VP = {{ W: 1440, H: 900, top: 0, pad: 24 }};
function lay() {{ return DM.layoutOutline(D.root, {{ vw: 1440, vh: 900 }}); }}
function cullAt(L, view, max) {{ return DM.cull(L, view, 1440, 900, 450, {{ top: 0, max: max }}); }}
"""


def test_the_scale_of_a_node_is_the_product_of_its_parents_boxes_over_the_scene_width(prepared):
    r = jsd("""
      const L = lay(), bad = [];
      for (const n of L.nodes) {
        if (!n.parent) { if (n.S !== 1 || n.ox !== 0) bad.push('root'); continue; }
        const l = n.node.lay, p = n.parent;
        if (Math.abs(n.kin - l.w / 1600) > 1e-12) bad.push(['kin', n.id]);
        if (Math.abs(n.S - p.S * l.w / 1600) > 1e-12) bad.push(['S', n.id]);
        if (Math.abs(n.ox - (p.ox + p.S * l.x)) > 1e-9 || Math.abs(n.oy - (p.oy + p.S * l.y)) > 1e-9) bad.push(['pos', n.id]);
        if (Math.abs(n.cardH * n.kin - l.h) > 1e-9) bad.push(['cardH', n.id]);
      }
      return { bad, v2: L.v2, W: L.W, H: L.rootH, n: L.nodes.length };""", seed(prepared))
    assert r == {"bad": [], "v2": True, "W": 1600, "H": 1000, "n": r["n"]} and r["n"] > 30


def test_faces_follow_the_width_with_hysteresis_at_every_threshold(prepared):
    r = jsd("""
      const n = { f: 1 }, out = {};
      for (const w of [10, 27.9, 28, 109, 110, 179, 180, 519, 520, 899, 900]) out[w] = DM.faceOfV2(n, w, -1).face;
      // going down: held by 6 %
      const held = DM.faceOfV2(n, 515, 4).face, dropped = DM.faceOfV2(n, 480, 4).face;
      const wide = DM.faceOfV2({ f: 2.4 }, 250, -1).face, open = DM.faceOfV2(n, 640, -1);
      return { out, held, dropped, wide, open: open.open };""", seed(prepared))
    assert r["out"] == {"10": "dot", "27.9": "dot", "28": "token", "109": "token", "110": "label", "179": "label", "180": "glance", "519": "glance", "520": "opening", "899": "opening", "900": "scene"}
    assert r["held"] == "opening" and r["dropped"] == "glance"
    assert r["wide"] == "opening" and 0.2 < r["open"] < 0.8


def test_the_view_that_frames_a_node_fits_its_own_frame(prepared):
    r = jsd("""
      const L = lay(), out = {};
      for (const id of ['roastery', 'roaster', 'roast-drum', 'cool']) {
        const v = DM.viewFor(L, [id], 'read', VP), n = L.byId[id];
        const w = 1600 * n.S * v.z, h = 1000 * n.S * v.z;
        out[id] = [Math.round(w), Math.round(h), +(w / 1440).toFixed(2)];
      }
      return out;""", seed(prepared))
    assert r["roastery"][0] == r["roastery"][0] and 1200 < r["roaster"][0] <= 1296 and 1200 < r["roast-drum"][0] <= 1296
    assert r["cool"][2] <= 0.5                      # a leaf with a small plate is shown at half the window's width, its scene round it


def test_flight_endpoints_are_exact_and_precision_holds_at_depth_six(prepared):
    r = jsd("""
      const L = lay();
      const a = DM.camOf(DM.viewFor(L, ['farms'], 'read', VP), 1440, 450), b = DM.camOf(DM.viewFor(L, ['cool'], 'read', VP), 1440, 450);
      const f = DM.flight(a, b, 1440);
      const s = f.at(0), e = f.at(1);
      const deepest = L.nodes.reduce((m, n) => n.depth > m.depth ? n : m, L.root);
      // a round trip through screen space at the deepest node: absolute -> screen -> absolute
      const v = DM.viewFor(L, [deepest.id], 'read', VP);
      const p = DM.toScreen(v, 1440, 450, deepest.ox + 3 * deepest.S, deepest.oy + 7 * deepest.S), q = DM.toAbs(v, 1440, 450, p.x, p.y);
      return { s: [s.cx === a.cx, s.w === a.w], e: [e.cx === b.cx, e.w === b.w], depth: deepest.depth, err: Math.abs(q.x - (deepest.ox + 3 * deepest.S)) / deepest.S, S: deepest.S };""", seed(prepared))
    assert r["s"] == [True, True] and r["e"] == [True, True] and r["depth"] >= 3 and r["err"] < 1e-6 and r["S"] < 1e-1


SYN = """
// an invented document of ~800 nodes: eight scenes of eight scenes of twelve leaves
function syn() {
  function leaf(i) { return { id: 'l' + i, name: 'L' + i, lay: null, plate: {} }; }
  let id = 0;
  function mk(depth, w, x, y) {
    const n = { id: 'n' + (id++), name: 'N', lay: { x: x, y: y, w: w, h: w * 0.3, shape: 'card' } };
    if (depth > 0) {
      n.scene = { kind: 'flow', lay: { links: Array.from({ length: 6 }, () => ({})) } };
      n.children = [];
      const k = depth === 1 ? 12 : 8;
      for (let i = 0; i < k; i++) n.children.push(mk(depth - 1, 320, 60 + (i %% 4) * 380, 200 + Math.floor(i / 4) * 130));
    }
    return n;
  }
  return mk(3, 320, 0, 0);
}
""".replace("%%", "%")


def test_cull_draws_at_most_72_frames_and_animates_at_most_40_paths_on_a_big_document():
    r = jsd("""
      const root = syn(); root.lay = undefined;
      const L = DM.layoutOutline(root, { vw: 1440, vh: 900 });
      let maxDrawn = 0, maxAnim = 0, count = L.nodes.length;
      for (const z of [0.7, 2, 6, 20, 80]) for (const [cx, cy] of [[800, 500], [300, 300], [1200, 800]]) {
        const view = { x: 720 - cx * z, y: 450 - cy * z, z: z };
        const out = DM.cull(L, view, 1440, 900, 450, { top: 0 });
        maxDrawn = Math.max(maxDrawn, out.length);
        maxAnim = Math.max(maxAnim, out.filter(i => i.anim).reduce((s, i) => s + i.n.nlinks, 0));
      }
      return { maxDrawn, maxAnim, count };""", SYN)
    assert r["count"] > 800 and r["maxDrawn"] <= 72 and r["maxAnim"] <= 40


def test_only_the_frame_under_the_centre_opens_among_equally_big_siblings(prepared):
    r = jsd("""
      const L = lay(), v = DM.viewFor(L, ['packing'], 'fit', VP);
      const out = cullAt(L, v, 72);
      const open = out.filter(i => i.n.parent && i.opened).map(i => i.n.id);
      const couriers = out.find(i => i.n.id === 'couriers');
      return { open, couriers: couriers ? couriers.fa : null };""", seed(prepared))
    assert r["open"] == ["packing"] and r["couriers"] in (None, "glance")


def test_reading_follows_the_opened_frame_under_the_centre(prepared):
    r = jsd("""
      const L = lay(), ids = [];
      for (const id of ['roastery', 'roaster', 'roast-drum', 'cool', 'packing']) {
        const v = DM.viewFor(L, [id], 'fit', VP);
        cullAt(L, v, 72);
        const n = DM.readingAt(L, v, 1440, 900, 450);
        ids.push(n && n.id);
      }
      return ids;""", seed(prepared))
    assert r == ["roastery", "roaster", "roast-drum", "cool", "packing"]


def test_v1_layout_is_untouched_by_the_v2_path():
    r = jsd("""
      const L = DM.layoutOutline({ id: 'a', title: 'A', summary: 'S', children: [{ id: 'b', title: 'B', summary: 'x', body: [{ kind: 'text', text: 't' }] }, { id: 'c', title: 'C', summary: 'y', body: [{ kind: 'text', text: 't' }] }] }, { portrait: false });
      return { v2: !!L.v2, W: L.W, kids: L.root.children.length };""")
    assert r["v2"] is False and r["W"] >= 1000 and r["kids"] == 2


def test_a_big_neighbour_of_the_open_part_is_drawn_aside_where_it_clears_the_open_frame(prepared):
    r = jsd("""
      const L = lay(), out = [];
      // every leaf of the fixture, framed: no part drawn aside may lie under the frame that is open beside it
      for (const n of L.nodes) {
        if (!n.parent || n.children.length) continue;
        const items = cullAt(L, DM.viewFor(L, [n.id], 'fit', VP), 72);
        const open = items.find(i => i.opened && i.n.id === n.id);
        if (!open) continue;
        const h = open.n.H * open.s;
        for (const i of items) if (i.aside) {
          const hit = i.x < open.x + open.wpx && open.x < i.x + i.wpx && i.y < open.y + h && open.y < i.y + i.n.cardH * i.s;
          out.push({ id: i.n.id, of: n.id, hit, sib: i.n.parent === open.n.parent, fa: i.fa });
        }
      }
      return out;""", seed(prepared))
    assert r and all(not i["hit"] and i["sib"] and i["fa"] == "glance" for i in r), r


def test_a_part_whose_frame_runs_past_its_scene_is_still_drawn_and_read_when_framed(prepared):
    # A part's frame is taller than its card, so a part at the bottom of its scene has a frame that runs past the scene's own
    # and over a neighbour's card. The part on the way to the target keeps its frame, and reach counts in culling and reading.
    r = jsd("""
      // a wide, low card of a container at the bottom of its scene: its frame (a third of the scene's height) runs past the scene's
      (function walk(n) {
        const kids = n.children || [];
        const c = kids.find(k => k.children && k.children.length && k.lay && !k.opens);
        if (n.scene && c) { c.lay.w = 800; c.lay.h = 100; c.lay.x = 400; c.lay.y = 880; return true; }
        return kids.some(walk);
      })(D.root);
      const L = lay(), bad = [];
      for (const n of L.nodes) {
        if (!(n.rY >= n.oy + n.H * n.S - 1e-9) || Math.abs(n.Hr * n.S - (n.rY - n.oy)) > 1e-9) bad.push(['reach', n.id]);
        for (const c of n.children) if (c.rY > n.rY + 1e-9) bad.push(['child past reach', c.id]);
      }
      const past = L.nodes.filter(n => n.parent && n.rY > n.parent.oy + n.parent.H * n.parent.S + 1e-9).length;
      for (const n of L.nodes) {
        if (n.node.opens) continue;
        L.lastOpen = {};
        for (let a = n; a && a.parent; a = a.parent) L.lastOpen[a.parent.id] = a.id;
        const v = DM.viewFor(L, [n.id], n.parent ? 'read' : 'fit', VP);
        const drawn = cullAt(L, v).some(it => it.n.id === n.id), read = DM.readingAt(L, v, 1440, 900, 450);
        if (!drawn || !read || read.id !== n.id) bad.push([n.id, drawn, read && read.id]);
      }
      return { bad, past };""", seed(prepared))
    assert r["past"] >= 1                           # the case is really there
    assert r["bad"] == []
