"""canvas-depth-math.js under node: layout, flight, tiers, cull, precision and range."""
from __future__ import annotations

from .helpers import jsd, needs_node

pytestmark = needs_node

# A synthetic tree: `fan` children to `depth` layers, every leaf with a one-line text block.
SEED = """
const FIX = require(%r);
function tree(fan, depth, id) {
  id = id || 'n';
  const n = { id: id, title: 'Title of ' + id, summary: 'Summary of ' + id + ' with a few more words in it' };
  if (depth === 0) { n.body = [{ kind: 'text', text: 'One line of text for ' + id }]; return n; }
  n.children = []; for (let i = 0; i < fan; i++) n.children.append ? 0 : n.children.push(tree(fan, depth - 1, id + i));
  return n;
}
const VP = { W: 1440, H: 900, top: 0, pad: 24 };
""" % str(__import__("pathlib").Path(__file__).parent / "fixtures" / "depth-mini.json")


def run(body):
    return jsd(body, SEED)


def test_layout_every_child_sits_inside_its_parent_and_siblings_do_not_overlap():
    r = run("""
      const L = DM.layoutOutline(tree(4, 3), { portrait: false }), W = L.W, bad = [];
      for (const n of L.nodes) {
        if (!n.parent) continue;
        const p = n.parent, k = p.k;
        if (n.lx < -1e-9 || n.ly < -1e-9 || n.lx + W * k > W + 1e-6 || n.ly + n.H * k > p.H + 1e-6) bad.push(['outside', n.id]);
        for (const s of p.children) {
          if (s === n || s.index < n.index) continue;
          const ox = Math.min(n.lx + W * k, s.lx + W * k) - Math.max(n.lx, s.lx), oy = Math.min(n.ly + n.H * k, s.ly + s.H * k) - Math.max(n.ly, s.ly);
          if (ox > 1e-6 && oy > 1e-6) bad.push(['overlap', n.id, s.id]);
        }
      }
      return { bad, count: L.nodes.length };""")
    assert r["bad"] == [] and r["count"] == 1 + 4 + 16 + 64


def test_layout_scale_floor_and_columns():
    r = run("""
      const L = DM.layoutOutline(tree(7, 2), { portrait: false });
      return { ks: L.nodes.filter(n => !n.leaf).map(n => [n.cols, n.k]), floor: DM.K.MIN_K };""")
    assert all(k >= r["floor"] for cols, k in r["ks"] if cols > 1)
    assert all(1 <= cols <= 4 for cols, _k in r["ks"])


def test_layout_is_deterministic_and_portrait_differs_from_landscape():
    r = run("""
      const a = JSON.stringify(DM.layoutOutline(tree(3, 3), { portrait: false }).nodes.map(n => [n.S, n.ox, n.oy, n.H, n.cols]));
      const b = JSON.stringify(DM.layoutOutline(tree(3, 3), { portrait: false }).nodes.map(n => [n.S, n.ox, n.oy, n.H, n.cols]));
      const p = DM.layoutOutline(tree(3, 3), { portrait: true });
      const l = DM.layoutOutline(tree(3, 3), { portrait: false });
      return { same: a === b, W: [l.W, p.W], cols: [l.root.cols, p.root.cols], h: [l.rootH, p.rootH], maxPortraitCols: Math.max(...p.nodes.map(n => n.cols)) };""")
    assert r["same"]
    assert r["W"] == [1600, 520] and r["h"][0] != r["h"][1] and r["maxPortraitCols"] <= 2


def test_layout_absolute_places_chain_through_the_scales_and_a_row_is_even():
    r = run("""
      const L = DM.layoutOutline(tree(2, 3), { portrait: false }), bad = [];
      for (const n of L.nodes) {
        if (!n.parent) continue;
        const p = n.parent;
        if (Math.abs(n.S - p.S * p.k) > 1e-12 || Math.abs(n.ox - (p.ox + p.S * n.lx)) > 1e-9 || Math.abs(n.oy - (p.oy + p.S * n.ly)) > 1e-9) bad.push(n.id);
      }
      const rows = {}; for (const n of L.nodes) if (n.parent) (rows[n.parent.id + ':' + n.ly] = rows[n.parent.id + ':' + n.ly] || []).push(n.H);
      return { bad, even: Object.values(rows).every(h => h.every(x => x === h[0])) };""")
    assert r["bad"] == [] and r["even"]


def test_a_taller_proof_makes_a_taller_leaf_and_a_later_open_scale():
    r = run("""
      const mk = body => DM.layoutOutline({ id: 'a', title: 'T', summary: 'S', body }, { portrait: false }).root;
      const small = mk([{ kind: 'text', text: 'hi' }]), long = mk([{ kind: 'text', text: 'word '.repeat(150) }]);
      const code = mk([{ kind: 'code', lines: Array.from({ length: 12 }, () => [['x', '#fff']]) }]);
      return { small: small.H, long: long.H, code: code.H, so: [small.openS, code.openS] };""")
    assert r["long"] > r["small"] and r["code"] > r["small"]
    assert r["so"][1] > r["so"][0] - 1e-9


def test_every_leaf_opens_at_a_scale_where_its_smallest_text_is_twelve_pixels():
    r = run("""
      const L = DM.layoutOutline(FIX.depth.root, { portrait: false });
      return L.nodes.filter(n => n.leaf).map(n => [n.id, n.openS, n.fs]);""")
    for nid, open_s, fs in r:
        assert open_s * fs >= 12 - 1e-9 or open_s >= 0.448, (nid, open_s, fs)


# ---- the flight ----
def test_flight_endpoints_are_exact_and_duration_is_clamped():
    r = run("""
      const a = { cx: 10, cy: 20, w: 1000 }, b = { cx: 900, cy: 300, w: 12 };
      const f = DM.flight(a, b, 1440);
      const near = DM.flight({ cx: 0, cy: 0, w: 100 }, { cx: 1, cy: 0, w: 100 }, 1440);
      const far = DM.flight({ cx: 0, cy: 0, w: 1e6 }, { cx: 5e5, cy: 5e5, w: 1e-3 }, 1440);
      return { s: f.at(0), e: f.at(1), d: [f.duration, near.duration, far.duration] };""")
    assert r["s"] == {"cx": 10, "cy": 20, "w": 1000} and r["e"] == {"cx": 900, "cy": 300, "w": 12}
    assert 450 <= r["d"][0] <= 1800 and r["d"][1] == 450 and r["d"][2] == 1800


def test_flight_zooms_out_between_two_far_apart_close_views():
    r = run("""
      const a = { cx: 0, cy: 0, w: 20 }, b = { cx: 5000, cy: 0, w: 20 };
      const f = DM.flight(a, b, 1440); let peak = 0;
      for (let k = 0; k <= 1.0001; k += 0.01) peak = Math.max(peak, f.at(Math.min(1, k)).w);
      return { peak };""")
    assert r["peak"] > 20 * 5


def test_flight_peak_is_never_below_the_wider_endpoint_when_apart():
    r = run("""
      let worst = Infinity;
      for (const [aw, bw, d] of [[100, 20, 400], [20, 100, 400], [1000, 1000, 50], [5, 5, 900]]) {
        const f = DM.flight({ cx: 0, cy: 0, w: aw }, { cx: d, cy: 0, w: bw }, 1440); let peak = 0;
        for (let k = 0; k <= 1.0001; k += 0.005) peak = Math.max(peak, f.at(Math.min(1, k)).w);
        worst = Math.min(worst, peak / Math.max(aw, bw));
      }
      return { worst };""")
    assert r["worst"] >= 1 - 1e-9


def test_flight_pure_zoom_is_exponential_and_equal_endpoints_stay():
    r = run("""
      const f = DM.flight({ cx: 3, cy: 4, w: 1000 }, { cx: 3, cy: 4, w: 10 }, 1440);
      const mid = f.at(0.5), same = DM.flight({ cx: 3, cy: 4, w: 77 }, { cx: 3, cy: 4, w: 77 }, 1440);
      return { mid, e: f.at(1), ratio: mid.w / 1000, want: Math.sqrt(10 / 1000), same: [same.at(0.5), same.duration] };""")
    assert abs(r["ratio"] - r["want"]) < 1e-9 and r["mid"]["cx"] == 3 and r["e"]["w"] == 10
    assert r["same"][0] == {"cx": 3, "cy": 4, "w": 77} and r["same"][1] == 450


def test_flight_moves_monotonically_toward_the_target_along_x():
    r = run("""
      const f = DM.flight({ cx: 0, cy: 0, w: 100 }, { cx: 800, cy: 0, w: 100 }, 1440); let prev = -1, ok = true;
      for (let k = 0; k <= 1; k += 0.02) { const c = f.at(k).cx; if (c < prev - 1e-9) ok = false; prev = c; }
      return { ok };""")
    assert r["ok"]


# ---- tiers ----
def test_frame_width_follows_the_window_shape():
    r = run("""
      const w = a => DM.frameWidth(a);
      return { wide: w(1.75), square: w(1.0), mid: w(1.33), tall: w(0.7), steps: [1.2, 1.3, 1.4, 1.5, 1.6, 1.7].map(w) };""")
    assert r["wide"] == 1600 and r["square"] == 1000 and r["tall"] == 1000 and 1000 < r["mid"] < 1600
    assert r["steps"] == sorted(r["steps"])


def test_a_wide_window_lays_a_frame_out_wide_and_low():
    r = run("""
      const wide = DM.layoutOutline(tree(5, 2), { vw: 1440, vh: 825 }), tall = DM.layoutOutline(tree(5, 2), { vw: 900, vh: 1000 });
      return { w: [wide.W, tall.W], ratio: [wide.rootH / wide.W, tall.rootH / tall.W], target: wide.target };""")
    assert r["w"][0] > r["w"][1]
    assert r["ratio"][0] < r["ratio"][1]
    # The root is close to the window's own shape (height over width 0.57), not a tall column.
    assert abs(r["ratio"][0] - r["target"]) < 0.25


def test_a_card_reads_at_its_size_and_never_below_the_natural_one():
    r = run("""
      const L = DM.layoutOutline(FIX.depth.root, { vw: 1440, vh: 825 }), K = DM.K, n = L.root.children[0];
      const at = s => DM.cardOf(n, s, L.W);
      const out = [0.05, 0.12, 0.2, 0.3, 0.45].map(s => { const c = at(s); return [s, c.tier, c.bt, c.bs]; });
      return { out, K: { CARD_T: K.CARD_T, TITLE_FS: K.TITLE_FS, BMAX: K.BMAX } };""")
    by = {s: (t, bt, bs) for s, t, bt, bs in r["out"]}
    assert by[0.05][0] == "sil"
    for s, t, bt, bs in r["out"]:
        assert bt >= 1 and bs >= 1 and bt <= r["K"]["BMAX"]
        if t != "sil" and bt < r["K"]["BMAX"]:
            # the boosted title is on screen at least 14.5 px, or already larger by itself
            assert r["K"]["TITLE_FS"] * bt * s >= r["K"]["CARD_T"] - 0.5


def test_a_frame_draws_its_children_only_when_it_is_open_and_holds_its_tier_six_percent():
    r = run("""
      const L = DM.layoutOutline(FIX.depth.root, { vw: 1440, vh: 825 }), K = DM.K, root = L.root, cy = VP.top + (VP.H - VP.top) / 2;
      const view = z => ({ x: VP.W / 2 - (L.W / 2) * z, y: cy - (root.H / 2) * z, z });
      const open = DM.cull(L, view(root.openS * 1.2), VP.W, VP.H, cy, {}), shut = DM.cull(L, view(root.openS * 0.7), VP.W, VP.H, cy, {});
      const kidsOpen = open.filter(f => f.n.parent === root).length, kidsShut = shut.filter(f => f.n.parent === root).length;
      const f = DM.faceOf(root, root.openS * 0.97, 2, L.W), g = DM.faceOf(root, root.openS * 0.9, 2, L.W);
      return { kidsOpen, kidsShut, rootShut: shut[0].tier, held: f.tier, dropped: g.tier, nKids: root.children.length };""")
    assert r["kidsOpen"] == r["nKids"] and r["kidsShut"] == 0
    assert r["rootShut"] in (0, 1)
    assert r["held"] == 2 and r["dropped"] != 2


# ---- cull ----
def test_cull_draws_at_most_80_frames_on_a_deep_three_fan_tree_at_any_view():
    r = run("""
      const L = DM.layoutOutline(tree(3, 8), { portrait: false });
      const R = DM.range(L, VP), cy = VP.top + (VP.H - VP.top) / 2, counts = [];
      const ids = ['n', 'n0', 'n01', 'n012', 'n0120', 'n01201', 'n012012', 'n0120120', 'n01201201'];
      for (const id of ids) {
        for (const mode of ['fit', 'read']) {
          const v = DM.viewFor(L, [id], mode, VP);
          for (const f of [0.5, 1, 3, 10]) {
            const z = Math.min(R.max, Math.max(R.min, v.z * f)), cx = (VP.W / 2 - v.x) / v.z, cyy = (cy - v.y) / v.z;
            const view = { x: VP.W / 2 - cx * z, y: cy - cyy * z, z };
            counts.push(DM.cull(L, view, VP.W, VP.H, cy, { top: 0 }).length);
          }
        }
      }
      return { max: Math.max(...counts), n: counts.length, total: L.nodes.length };""")
    assert r["total"] > 9000 and r["max"] <= 80 and r["n"] == 72


def test_cull_prunes_what_is_off_screen_and_what_is_under_eight_pixels():
    r = run("""
      const L = DM.layoutOutline(FIX.depth.root, { portrait: false }), cy = VP.H / 2;
      const rootFit = DM.viewFor(L, ['tour'], 'fit', VP);
      const all = DM.cull(L, rootFit, VP.W, VP.H, cy, {});
      const far = DM.cull(L, { x: -1e7, y: -1e7, z: rootFit.z }, VP.W, VP.H, cy, {});
      const tiny = DM.cull(L, { x: rootFit.x, y: rootFit.y, z: 0.004 }, VP.W, VP.H, cy, {});
      return { ids: all.map(f => f.n.id), far: far.length, tiny: tiny.length, firstTier: all[0].tier };""")
    assert r["ids"][0] == "tour" and "kitchen" in r["ids"] and r["far"] == 0 and r["tiny"] == 0 and r["firstTier"] == 2


def test_cull_marks_a_frame_too_big_for_a_css_scale_as_having_no_face_but_still_draws_its_children():
    r = run("""
      const L = DM.layoutOutline(FIX.depth.root, { portrait: false }), cy = VP.H / 2;
      const v = DM.viewFor(L, ['oven-fan'], 'read', VP), z = 40;
      const cx = (VP.W / 2 - v.x) / v.z, cyy = (cy - v.y) / v.z;
      const view = { x: VP.W / 2 - cx * z, y: cy - cyy * z, z };
      const list = DM.cull(L, view, VP.W, VP.H, cy, { top: 0 });
      return list.map(f => [f.n.id, f.face, f.s]);""")
    by = {i: (face, s) for i, face, s in r}
    assert by["tour"][0] is False and by["oven-fan"][0] is True and by["oven-fan"][1] <= 10


# ---- precision, range, framing ----
def test_precision_round_trip_at_depth_ten_at_the_deepest_zoom():
    r = run("""
      const L = DM.layoutOutline(tree(2, 10), { portrait: false }), R = DM.range(L, VP), cy = VP.H / 2;
      const deep = L.nodes.filter(n => n.depth === 10).pop();
      const v0 = DM.viewFor(L, [deep.id], 'read', VP), cx = (VP.W / 2 - v0.x) / v0.z, cyy = (cy - v0.y) / v0.z;
      let worst = 0;
      // At the deepest zoom the range allows, and at a million (far past it): a screen pixel survives the round trip.
      for (const z of [R.max, 1e6]) {
      const view = { x: VP.W / 2 - cx * z, y: cy - cyy * z, z };
      for (const [sx, sy] of [[0, 0], [720, 450], [1440, 900], [13.37, 801.9], [1000.5, 3.25]]) {
        const a = DM.toAbs(view, VP.W, cy, sx, sy), b = DM.toScreen(view, VP.W, cy, a.x, a.y);
        worst = Math.max(worst, Math.abs(b.x - sx), Math.abs(b.y - sy));
      }
      // The deepest frame's corner: absolute -> screen -> absolute, in screen pixels.
      const s = DM.toScreen(view, VP.W, cy, deep.ox, deep.oy), back = DM.toAbs(view, VP.W, cy, s.x, s.y);
      worst = Math.max(worst, Math.abs(back.x - deep.ox) * z, Math.abs(back.y - deep.oy) * z);
      }
      return { worst, zmax: R.max, S: deep.S, scale: deep.S * R.max };""")
    assert r["worst"] < 0.01
    assert r["zmax"] > 1e3 and abs(r["scale"] - 4) < 1e-9


def test_range_fits_the_root_at_the_least_and_a_leaf_at_four_times_at_the_most():
    r = run("""
      const L = DM.layoutOutline(FIX.depth.root, { portrait: false }), R = DM.range(L, VP);
      const fit = DM.viewFor(L, ['tour'], 'fit', VP);
      return { R, fitZ: fit.z, minS: L.minS };""")
    assert r["R"]["min"] <= r["fitZ"] and abs(r["R"]["max"] - 4 / r["minS"]) < 1e-6 and r["R"]["max"] > r["R"]["min"]


def test_view_for_fits_a_node_and_reads_a_leaf_at_or_above_its_open_scale():
    r = run("""
      const L = DM.layoutOutline(FIX.depth.root, { portrait: false }), out = {};
      for (const id of ['tour', 'kitchen', 'oven-door', 'shed']) {
        const v = DM.viewFor(L, [id], 'read', VP), n = L.byId[id];
        out[id] = { z: v.z, s: n.S * v.z, open: n.openS, left: v.x + n.ox * v.z, top: v.y + n.oy * v.z, w: L.W * n.S * v.z, h: n.H * n.S * v.z };
      }
      const two = DM.viewFor(L, ['pantry', 'shed'], 'fit', VP), a = L.byId.pantry, b = L.byId.shed;
      out.two = { x0: two.x + a.ox * two.z, x1: two.x + (b.ox + L.W * b.S) * two.z, y1: two.y + (b.oy + b.H * b.S) * two.z };
      return out;""")
    assert r["tour"]["s"] * 1000 <= 1440 and r["tour"]["h"] <= 900 * 0.91
    for nid in ("oven-door", "shed"):
        assert r[nid]["s"] >= r[nid]["open"] - 1e-9
    assert 0 <= r["two"]["x0"] and r["two"]["x1"] <= 1440 and r["two"]["y1"] <= 900


def test_a_node_that_fits_the_window_but_not_its_padding_is_centred_not_anchored():
    r = run("""
      const L = DM.layoutOutline(FIX.depth.root, { portrait: false }), n = L.byId['oven-door'], bh = n.H * n.S;
      // find a window height that is 10 px taller than the node at its own reading zoom: it fits, but not with 24 px padding.
      let H = 300, v;
      for (let i = 0; i < 8; i++) { v = DM.viewFor(L, ['oven-door'], 'read', { W: 100000, H: H, top: 0, pad: 24 }); H = Math.ceil(bh * v.z) + 10; }
      const vp = { W: 100000, H: H, top: 0, pad: 24 };
      v = DM.viewFor(L, ['oven-door'], 'read', vp);
      const h = bh * v.z, top = v.y + n.oy * v.z;
      return { gap: vp.H - h, top, bottom: vp.H - (top + h) };""")
    assert 8 < r["gap"] < 12, r
    assert r["top"] > 3 and abs(r["top"] - r["bottom"]) < 1e-6, r


def test_reading_is_the_deepest_frame_under_the_centre_that_reads():
    r = run("""
      const L = DM.layoutOutline(FIX.depth.root, { portrait: false }), cy = VP.H / 2, out = {};
      for (const id of ['tour', 'kitchen', 'oven', 'oven-fan', 'shed']) {
        const v = DM.viewFor(L, [id], 'read', VP), n = DM.readingAt(L, v, VP.W, VP.H, cy);
        out[id] = n && n.id;
      }
      out.zoomedOut = DM.readingAt(L, { x: 0, y: 0, z: 0.1 }, VP.W, VP.H, cy);
      return out;""")
    assert r["tour"] == "tour" and r["kitchen"] == "kitchen" and r["oven-fan"] == "oven-fan" and r["shed"] == "shed"
    assert r["oven"] == "oven" and r["zoomedOut"] is None


def test_the_camera_and_view_convert_both_ways():
    r = run("""
      const v = { x: -1234.5, y: 77.25, z: 3.5 }, cy = 400;
      const c = DM.camOf(v, 1440, cy), back = DM.viewOfCam(c, 1440, cy);
      return { v, back };""")
    for k in "xyz":
        assert abs(r["v"][k] - r["back"][k]) < 1e-9


def test_a_code_line_that_wraps_at_spaces_takes_the_rows_the_page_gives_it():
    r = run("""
      const line = (n, indent) => [[' '.repeat(indent) + ('word ').repeat(Math.ceil(n / 5)).slice(0, n), '#fff']];
      const h = (w, lines) => DM.blockSize({ kind: 'code', lines }, w).h;
      const one = h(900, [line(60, 0)]), narrow = h(418, [line(60, 0)]), indented = h(418, [line(60, 8)]);
      return { one, narrow, indented, gap: DM.blockSize({ kind: 'code', lines: [{ gap: true }] }, 900).h };""")
    assert r["narrow"] > r["one"] and r["indented"] >= r["narrow"] and r["gap"] > 0


def test_a_start_view_reads_the_root_where_a_fit_would_be_a_speck():
    r = run("""
      const L = DM.layoutOutline(tree(7, 3), { portrait: true }), phone = { W: 390, H: 844, top: 73, pad: 12 };
      const fit = DM.viewFor(L, [L.root.id], 'fit', phone), start = DM.viewFor(L, [L.root.id], 'start', phone);
      return { fit: fit.z * L.root.S, start: start.z * L.root.S, open: L.root.readS, top: start.y };""")
    assert r["fit"] < 0.4 <= r["start"] and r["start"] >= 1.1 * r["open"] - 1e-9 and abs(r["top"] - (73 + 12)) < 1e-9
