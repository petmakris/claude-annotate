"""The Zoomable's layout: every container's scene, placed at build time in a fixed 1600 x 1000 space (su).

Pure Python 3, no dependencies, no clock, no randomness: the same manifest gives byte-identical numbers (the tests
hold it to that). `bake(root)` writes, for every container, `scene.lay` (headers, legend, rail, bands, clusters, links
as polygons, ports) and for every child its box `lay = {x, y, w, h, shape}` in the PARENT's su; the page only draws
what is here. `layout(node)` does one scene and returns it with a `problems` list (capacity, margins, overlaps), which
`depth.check_depth` turns into errors. The format is skills/canvas/references/depth-contract.md, section 3b.
"""
from __future__ import annotations

import math
from typing import Any

SCENE_W, SCENE_H = 1600, 1000
MARGIN = 60
HEAD_Y, HEAD_H = 150, 26
CONTENT_Y, CONTENT_H = 180, 780          # 180..960
CONTENT_H_RAIL = 600                     # 180..780, the rail takes 800..960
RAIL_Y, RAIL_H = 800, 160
LABEL_W = 200                            # the label column of a stack band or a lanes lane
GUTTER = 64
LEGEND_BOX = (1060, 22, 480)
HEADER_BOX = (60, 40, 900, 80)

KINDS = ("flow", "hub", "stack", "loop", "lanes", "timeline", "field")
SHAPES = ("card", "card-compact", "hero", "medallion", "step", "tile", "bead")
HEAVY = ("card", "card-compact", "hero")
BOX = {"card": (320, 96), "card-compact": (320, 76), "hero": (320, 236), "medallion": (132, 150), "step": (140, 150), "bead": (88, 22)}
TILE_W = {1: 120, 2: 150, 3: 190, 4: 225, 5: 260}
TILE_H = {1: 120, 2: 130, 3: 150, 4: 165, 5: 180}
DEFAULT_SHAPE = {"flow": "card", "hub": "medallion", "stack": "tile", "loop": "medallion", "lanes": "step", "timeline": "card-compact", "field": "tile"}
SLOT_KEYS = {
    "flow": {"col", "row", "order"}, "hub": {"side", "group", "order"}, "stack": {"band", "order", "weight"}, "loop": {"order"},
    "lanes": {"lane", "step", "order"}, "timeline": {"order"}, "field": {"group", "weight", "order"},
}
STATE_ORDER = ("bad", "warn", "ready", "ok", "idle")     # worst first
DOT_SECONDS = {"ok": 2.4, "ready": 5.6}                  # any other state: the dots stand still
NAME_FS = {"card": 19.0, "card-compact": 18.0, "hero": 22.0, "medallion": 16.0, "step": 16.0, "tile": 16.0}
EM = 0.54                                                # average glyph width in em, the estimator the page's maths uses
MIN_FS = 11.6                                            # 9 px at the 0.774 px/su of a fit view of 1440 x 900
MAX_TRUNK = 48.0
SAMPLES = 28


def r1(v: float) -> float:
    v = round(v, 1)
    return 0.0 if v == 0 else v


# ── Parts ──────────────────────────────────────────────────────────────────────────────────────────────────────

def shape_of(node: dict, kind: str) -> str:
    return node.get("shape") or DEFAULT_SHAPE[kind]


def size_of(node: dict, kind: str, shape: str | None = None) -> tuple[str, float, float]:
    shape = shape or shape_of(node, kind)
    if shape == "tile":
        wt = int((node.get("slot") or {}).get("weight", 2))
        wt = min(5, max(1, wt))
        return shape, TILE_W[wt], TILE_H[wt]
    w, h = BOX[shape]
    return shape, w, h


def identifier(name: str) -> bool:
    return " " not in name and any(c in name for c in "-_/.")


def wrap_count(text: str, per: int) -> int:
    """Lines a name takes in `per` characters: words wrap at spaces; an identifier also at - _ and /."""
    if per < 1:
        return 99
    pieces: list[str] = []
    for word in text.split():
        cur = ""
        for ch in word:
            cur += ch
            if ch in "-_/" and len(cur) > 1:
                pieces.append(cur)
                cur = ""
        if cur:
            pieces.append(cur)
        pieces.append(" ")
    lines, cur = 1, 0
    for p in pieces:
        if p == " ":
            cur += 1
            continue
        n = len(p)
        if cur + n > per and cur > 0:
            lines += 1
            cur = 0
        while n > per:
            lines += 1
            n -= per
        cur += n
    return lines


def name_room(shape: str, w: float) -> float:
    """The width a name has beside or under the picture, in su."""
    if shape in ("card", "card-compact"):
        return w - 22 - (60 if shape == "card" else 48) - 14 - 14
    if shape == "hero":
        return w - 40
    return w - 8


def name_lines(node: dict, shape: str, w: float) -> int:
    fs = NAME_FS.get(shape, 16.0)
    per = int(name_room(shape, w) // (max(MIN_FS, fs * 0.85) * EM))
    return wrap_count(node.get("name", ""), per)


# ── Rollup and states ──────────────────────────────────────────────────────────────────────────────────────────

def leaf_states(node: dict) -> list[str]:
    kids = node.get("children") or []
    if not kids:
        return [node["state"]] if node.get("state") else []
    out: list[str] = []
    for c in kids:
        out += leaf_states(c)
    return out


def worst(states: list[str]) -> str | None:
    return min(states, key=STATE_ORDER.index) if states else None


def set_rollup(node: dict) -> None:
    """node['rollup'] = {state, n}: the worst state among the leaves below, and how many leaves are in it (bad or warn)."""
    kids = node.get("children") or []
    for c in kids:
        set_rollup(c)
    if not kids:
        node["rollup"] = {"state": node.get("state"), "n": 0}
        return
    sts = leaf_states(node)
    w = worst(sts)
    node["rollup"] = {"state": w, "n": sts.count(w) if w in ("bad", "warn") else 0}


def eff_state(node: dict) -> str | None:
    return node.get("state") or (node.get("rollup") or {}).get("state")


# ── Link geometry ──────────────────────────────────────────────────────────────────────────────────────────────

def cubic(p0, p1, p2, p3, t):
    u = 1 - t
    return (u * u * u * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t * t * t * p3[0],
            u * u * u * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t * t * t * p3[1])


def curve_points(a: tuple[float, float], b: tuple[float, float], horizontal: bool) -> tuple[list[tuple[float, float]], tuple[float, float]]:
    """The S-curve between two anchors: its samples and the point at t = 0.5."""
    if horizontal:
        dx = max(38.0, 0.5 * abs(b[0] - a[0])) * (1 if b[0] >= a[0] else -1)
        p1, p2 = (a[0] + dx, a[1]), (b[0] - dx, b[1])
    else:
        dy = max(38.0, 0.5 * abs(b[1] - a[1])) * (1 if b[1] >= a[1] else -1)
        p1, p2 = (a[0], a[1] + dy), (b[0], b[1] - dy)
    pts = [cubic(a, p1, p2, b, i / SAMPLES) for i in range(SAMPLES + 1)]
    return pts, cubic(a, p1, p2, b, 0.5)


def ribbon_polygon(pts: list[tuple[float, float]], w0: float, w1: float) -> list[tuple[float, float]]:
    n = len(pts)
    left, right = [], []
    for i, (x, y) in enumerate(pts):
        j0, j1 = max(0, i - 1), min(n - 1, i + 1)
        dx, dy = pts[j1][0] - pts[j0][0], pts[j1][1] - pts[j0][1]
        ln = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / ln, dx / ln
        t = i / (n - 1)
        s = t * t * (3 - 2 * t)
        hw = (w0 + (w1 - w0) * s) / 2
        left.append((x + nx * hw, y + ny * hw))
        right.append((x - nx * hw, y - ny * hw))
    return left + right[::-1]


def path_of(pts: list[tuple[float, float]], close: bool = False) -> str:
    s = "M" + " L".join(f"{r1(x)} {r1(y)}" for x, y in pts)
    return s + (" Z" if close else "")


def clip_to_box(box: dict, toward: tuple[float, float]) -> tuple[float, float]:
    """Where the ray from a box's centre to a point leaves the box."""
    cx, cy = box["x"] + box["w"] / 2, box["y"] + box["h"] / 2
    dx, dy = toward[0] - cx, toward[1] - cy
    if dx == 0 and dy == 0:
        return cx, cy
    sx = (box["w"] / 2) / abs(dx) if dx else math.inf
    sy = (box["h"] / 2) / abs(dy) if dy else math.inf
    s = min(sx, sy)
    return cx + dx * s, cy + dy * s


def thickness(link: dict) -> float:
    if link.get("kind", "ribbon") != "ribbon":
        return 3.0
    return min(MAX_TRUNK, 10.0 + 8.0 * (int(link.get("weight", 1)) - 1))


# ── The layout of one scene ────────────────────────────────────────────────────────────────────────────────────

class Scene:
    def __init__(self, node: dict):
        self.node = node
        self.sc = node["scene"]
        self.kind = self.sc["kind"]
        self.kids = node.get("children") or []
        self.problems: list[str] = []
        self.boxes: dict[str, dict] = {}
        self.rail_ids = list((self.sc.get("rail") or {}).get("members") or [])
        self.parts = [c for c in self.kids if c["id"] not in self.rail_ids]
        self.lay: dict[str, Any] = {"heads": [], "links": [], "ports": []}
        self.vertical_only = False
        self.fixed: dict[str, tuple[tuple[float, float], tuple[float, float]]] = {}   # timeline: anchors on the axis

    # -- helpers
    def put(self, c: dict, x: float, y: float, shape: str | None = None) -> dict:
        sh, w, h = size_of(c, self.kind, shape)
        box = {"x": r1(x), "y": r1(y), "w": w, "h": h, "shape": sh}
        self.boxes[c["id"]] = box
        return box

    def problem(self, text: str) -> None:
        self.problems.append(text)

    @property
    def area_h(self) -> int:
        return CONTENT_H_RAIL if self.rail_ids else CONTENT_H

    def links(self) -> list[dict]:
        return [l for l in self.sc.get("links") or [] if isinstance(l, dict)]

    def kid(self, cid: str) -> dict | None:
        return next((c for c in self.kids if c["id"] == cid), None)

    # -- the rail: a band along the bottom, its members as medallions
    def place_rail(self) -> None:
        rail = self.sc.get("rail")
        if not rail:
            return
        members = [self.kid(i) for i in self.rail_ids if self.kid(i)]
        n = len(members)
        self.lay["rail"] = {"x": MARGIN, "y": RAIL_Y, "w": SCENE_W - 2 * MARGIN, "h": RAIL_H, "title": rail.get("title", ""), "icon": rail.get("icon"), "count": n}
        if not n:
            return
        x0, x1 = MARGIN + LABEL_W + 20, SCENE_W - MARGIN - 20
        w = BOX["medallion"][0]
        if n * w + (n - 1) * 20 > x1 - x0:
            self.problem(f"rail: {n} members do not fit in {x1 - x0:.0f} su")
        gap = min(60.0, (x1 - x0 - n * w) / max(1, n - 1)) if n > 1 else 0
        total = n * w + (n - 1) * gap
        start = x0 + (x1 - x0 - total) / 2
        for i, c in enumerate(members):
            self.put(c, start + i * (w + gap), RAIL_Y + (RAIL_H - BOX["medallion"][1]) / 2, "medallion")

    # -- flow
    def ranks(self) -> list[list[dict]]:
        ids = [c["id"] for c in self.parts]
        rank = {i: 0 for i in ids}
        edges = [(l["from"], l["to"]) for l in self.links() if l.get("kind", "ribbon") in ("ribbon", "trigger", "call") and l.get("from") in rank and l.get("to") in rank]
        for _ in range(len(ids)):
            moved = False
            for a, b in edges:
                if rank[b] < rank[a] + 1 and rank[a] + 1 < len(ids):
                    rank[b] = rank[a] + 1
                    moved = True
            if not moved:
                break
        cols: dict[int, list[dict]] = {}
        for c in self.parts:
            cols.setdefault(rank[c["id"]], []).append(c)
        out = [cols[k] for k in sorted(cols)]
        while len(out) > 5:
            i = min(range(len(out) - 1), key=lambda j: (len(out[j]) + len(out[j + 1]), j))
            out[i:i + 2] = [out[i] + out[i + 1]]
        return out

    def flow(self) -> None:
        cols_decl = self.sc.get("cols")
        heads: list[dict | None] = []
        if cols_decl:
            index = {c["id"]: i for i, c in enumerate(cols_decl)}
            groups: list[list[dict]] = [[] for _ in cols_decl]
            for c in self.parts:
                col = (c.get("slot") or {}).get("col")
                if col in index:
                    groups[index[col]].append(c)
                else:
                    self.problem(f"{c['id']}: slot.col {col!r} names no column")
            spans = [int(c.get("span", 1)) for c in cols_decl]
            heads = list(cols_decl)
        else:
            groups = self.ranks()
            spans = [1] * len(groups)
            heads = [None] * len(groups)
        sub = sum(spans)
        if sub > 5:
            self.problem(f"flow: {sub} sub-columns; at most 5")
        colw = int(min(320, (SCENE_W - 2 * MARGIN - (sub - 1) * GUTTER) // max(1, sub)) // 2 * 2)
        gut = min(240.0, (SCENE_W - 2 * MARGIN - sub * colw) / (sub - 1)) if sub > 1 else 0.0
        total = sub * colw + (sub - 1) * gut
        left = MARGIN + (SCENE_W - 2 * MARGIN - total) / 2
        # crossing reduction by barycentre, unless every part of a column carries a slot.row
        order = [list(g) for g in groups]
        for gi, g in enumerate(order):
            if any((c.get("slot") or {}).get("row") is not None for c in g):
                g.sort(key=lambda c: ((c.get("slot") or {}).get("row", 99), c["id"]))
        col_of = {c["id"]: gi for gi, g in enumerate(order) for c in g}
        fixed = {gi for gi, g in enumerate(order) if any((c.get("slot") or {}).get("row") is not None for c in g)}
        self.crossings_before = self.count_crossings(order, col_of)
        for sweep in range(4):
            rng = range(1, len(order)) if sweep % 2 == 0 else range(len(order) - 2, -1, -1)
            for gi in rng:
                if gi in fixed or len(order[gi]) < 2:
                    continue
                pos = {c["id"]: (i / max(1, len(g) - 1) if len(g) > 1 else 0.5) for g in order for i, c in enumerate(g)}
                keyed = []
                for i, c in enumerate(order[gi]):
                    nb = []
                    for l in self.links():
                        for me, other in ((l.get("to"), l.get("from")), (l.get("from"), l.get("to"))):
                            if me == c["id"] and other in col_of and (col_of[other] < gi if sweep % 2 == 0 else col_of[other] > gi):
                                nb.append(pos[other])
                    keyed.append(((sum(nb) / len(nb)) if nb else i / max(1, len(order[gi]) - 1), c["id"], c))
                keyed.sort(key=lambda t: (t[0], t[1]))
                order[gi] = [t[2] for t in keyed]
        self.crossings_after = self.count_crossings(order, col_of)
        # place
        sx = 0
        for gi, g in enumerate(order):
            span = spans[gi]
            lanes_n = span
            buckets: list[list[dict]] = [[] for _ in range(lanes_n)]
            for i, c in enumerate(g):
                buckets[i % lanes_n].append(c)
            for bi, bucket in enumerate(buckets):
                x = left + (sx + bi) * (colw + gut)
                sizes = [size_of(c, "flow", ("card" if c.get("shape") in (None, "card") else c.get("shape"))) for c in bucket]
                gap = 12 if all(s[0] == "card-compact" for s in sizes) else 14
                tot = sum(s[2] for s in sizes) + gap * max(0, len(sizes) - 1)
                if tot > self.area_h:
                    self.problem(f"column {gi + 1} holds {len(bucket)} parts, {tot:.0f} su tall in {self.area_h} su")
                y = CONTENT_Y + (self.area_h - tot) / 2
                for c, (sh, w, h) in zip(bucket, sizes):
                    w2 = min(w, colw) if sh in ("card", "card-compact", "hero") else w
                    self.put(c, x + (colw - w2) / 2, y, sh)
                    self.boxes[c["id"]]["w"] = w2
                    y += h + gap
            if heads[gi]:
                hd = heads[gi]
                xh = left + sx * (colw + gut)
                wh = span * colw + (span - 1) * gut
                self.lay["heads"].append(self.head(hd, xh, wh, g))
            sx += span
        self.col_span = [(left + sum(spans[:gi]) * (colw + gut), spans[gi] * colw + (spans[gi] - 1) * gut) for gi in range(len(order))]

    def count_crossings(self, order, col_of) -> int:
        pos = {c["id"]: i for g in order for i, c in enumerate(g)}
        ls = [l for l in self.links() if l.get("from") in col_of and l.get("to") in col_of and col_of[l["from"]] != col_of[l["to"]]]
        n = 0
        for i in range(len(ls)):
            for j in range(i + 1, len(ls)):
                a, b = ls[i], ls[j]
                if (col_of[a["from"]], col_of[a["to"]]) != (col_of[b["from"]], col_of[b["to"]]):
                    continue
                if (pos[a["from"]] - pos[b["from"]]) * (pos[a["to"]] - pos[b["to"]]) < 0:
                    n += 1
        return n

    def head(self, h: dict, x: float, w: float, parts: list[dict]) -> dict:
        mode = h.get("count", "parts")
        count = None if mode == "none" else (sum(int(p.get("count", 1)) for p in parts) if mode == "sum" else len(parts))
        sts = [eff_state(p) for p in parts if eff_state(p)]
        roll = {s: sts.count(s) for s in STATE_ORDER if sts.count(s)}
        return {"x": r1(x), "y": HEAD_Y, "w": r1(w), "text": h.get("title", ""), "count": count, "roll": roll}

    # -- hub
    def hub(self) -> None:
        hero = next((c for c in self.parts if c.get("shape") == "hero"), None)
        if hero is None:
            self.problem("hub: needs one hero")
            return
        hw, hh = BOX["hero"]
        gy = CONTENT_Y + (self.area_h - hh) / 2
        self.put(hero, (SCENE_W - hw) / 2, gy, "hero")
        groups = {g["id"]: g for g in self.sc.get("groups") or []}
        sides: dict[str, list[dict]] = {"left": [], "right": []}
        for c in self.parts:
            if c is hero:
                continue
            sl = c.get("slot") or {}
            side = sl.get("side") or (groups.get(sl.get("group")) or {}).get("side") or "left"
            sides["left" if side == "left" else "right"].append(c)
        for side, lst in sides.items():
            lst.sort(key=lambda c: ((c.get("slot") or {}).get("order", 99), self.parts.index(c)))
            n = len(lst)
            if not n:
                continue
            sizes = [size_of(c, "hub") for c in lst]
            tallest = max(s[2] for s in sizes)
            pitch = min(tallest + 20, self.area_h / n)
            if pitch < tallest + 6:
                self.problem(f"hub: {n} parts on the {side} do not fit; use card-compact or move some")
            for i, (c, (sh, w, h)) in enumerate(zip(lst, sizes)):
                t = (i + 0.5) / n
                bow = 40 * (1 - (2 * t - 1) ** 2)
                cy = CONTENT_Y + self.area_h / 2 + (i - (n - 1) / 2) * pitch
                cx = (300 + bow) if side == "left" else (SCENE_W - 300 - bow)
                self.put(c, cx - w / 2, cy - h / 2, sh)
            # group headers over each arc
        for gdef in self.sc.get("groups") or []:
            side = gdef.get("side", "left")
            lst = sides["left" if side == "left" else "right"]
            members = [c for c in lst if (c.get("slot") or {}).get("group") == gdef["id"]] or lst
            cx = 300 if side == "left" else SCENE_W - 300
            self.lay["heads"].append(self.head(gdef, cx - 160, 320, members))

    # -- stack
    def stack(self) -> None:
        bands = self.sc.get("bands") or []
        idx = {b["id"]: i for i, b in enumerate(bands)}
        gap = 14
        avail = self.area_h - gap * (len(bands) - 1)
        per: list[list[dict]] = [[] for _ in bands]
        for c in self.parts:
            bi = idx.get((c.get("slot") or {}).get("band"))
            if bi is None:
                self.problem(f"{c['id']}: slot.band names no band")
            else:
                per[bi].append(c)
        weights = [max(1, sum(int((c.get("slot") or {}).get("weight", 2)) for c in p)) for p in per]
        hs = [min(240.0, max(150.0, avail * w / sum(weights))) for w in weights]
        if sum(hs) > avail:
            f = avail / sum(hs)
            hs = [h * f for h in hs]
        y = CONTENT_Y + (self.area_h - (sum(hs) + gap * (len(bands) - 1))) / 2
        self.lay["bands"] = []
        x0, x1 = MARGIN + LABEL_W + 16, SCENE_W - MARGIN - 16
        for bi, b in enumerate(bands):
            h = hs[bi]
            self.lay["bands"].append({"id": b["id"], "title": b.get("title", ""), "icon": b.get("icon"), "x": MARGIN, "y": r1(y), "w": SCENE_W - 2 * MARGIN, "h": r1(h), "count": len(per[bi])})
            lst = sorted(per[bi], key=lambda c: ((c.get("slot") or {}).get("order", 99), self.parts.index(c)))
            sizes = [size_of(c, "stack") for c in lst]
            # row-pack
            rows: list[list[tuple[dict, tuple]]] = [[]]
            cur = 0.0
            for c, s in zip(lst, sizes):
                if rows[-1] and cur + s[1] > x1 - x0:
                    rows.append([])
                    cur = 0.0
                rows[-1].append((c, s))
                cur += s[1] + 20
            rh = [max(s[2] for _, s in r) if r else 0 for r in rows]
            tot = sum(rh) + 12 * (len(rows) - 1)
            if tot > h - 12:
                self.problem(f"band {b['id']} holds {len(lst)} parts, {tot:.0f} su tall in {h:.0f} su")
            yy = y + (h - tot) / 2
            for r, hh in zip(rows, rh):
                rw = sum(s[1] for _, s in r) + 20 * (len(r) - 1)
                xx = x0 + (x1 - x0 - rw) / 2
                for c, s in r:
                    self.put(c, xx, yy + (hh - s[2]) / 2, s[0])
                    xx += s[1] + 20
                yy += hh + 12
            y += h + gap
        self.vertical_only = True

    # -- loop
    def loop(self) -> None:
        n = len(self.parts)
        cx, cy, rx, ry = 800.0, 570.0, 520.0, 290.0
        self.lay["track"] = {"cx": cx, "cy": cy, "rx": rx, "ry": ry}
        parts = sorted(self.parts, key=lambda c: ((c.get("slot") or {}).get("order", 99), self.parts.index(c)))
        self.loop_angle: dict[str, float] = {}
        for i, c in enumerate(parts):
            th = math.radians(-150 + i * 360 / max(1, n))
            self.loop_angle[c["id"]] = th
            sh, w, h = size_of(c, "loop")
            self.put(c, cx + rx * math.cos(th) - w / 2, cy + ry * math.sin(th) - h / 2, sh)
        self.loop_order = [c["id"] for c in parts]

    # -- lanes
    def lanes(self) -> None:
        lanes, steps = self.sc.get("lanes") or [], self.sc.get("steps") or []
        li, si = {l["id"]: i for i, l in enumerate(lanes)}, {s["id"]: i for i, s in enumerate(steps)}
        gap = 10
        lh = min(380.0, (self.area_h - gap * (len(lanes) - 1)) / max(1, len(lanes)))
        x0 = MARGIN + LABEL_W
        cw = (SCENE_W - MARGIN - x0) / max(1, len(steps))
        total = lh * len(lanes) + gap * (len(lanes) - 1)
        y0 = CONTENT_Y + (self.area_h - total) / 2
        self.lay["lanes"] = [{"id": l["id"], "title": l.get("title", ""), "icon": l.get("icon"), "x": MARGIN, "y": r1(y0 + i * (lh + gap)), "w": SCENE_W - 2 * MARGIN, "h": r1(lh)} for i, l in enumerate(lanes)]
        cells: dict[tuple[int, int], list[dict]] = {}
        for c in self.parts:
            sl = c.get("slot") or {}
            if sl.get("lane") not in li or sl.get("step") not in si:
                self.problem(f"{c['id']}: slot lane or step names none")
                continue
            cells.setdefault((li[sl["lane"]], si[sl["step"]]), []).append(c)
        for (l, s), lst in sorted(cells.items()):
            sizes = [size_of(c, "lanes") for c in lst]
            tot = sum(z[2] for z in sizes) + 10 * (len(sizes) - 1)
            if tot > lh - 8:
                self.problem(f"lane {lanes[l]['id']}, step {steps[s]['id']}: {len(lst)} parts, {tot:.0f} su in {lh:.0f}")
            yy = y0 + l * (lh + gap) + (lh - tot) / 2
            for c, z in zip(lst, sizes):
                if z[1] > cw - 10:
                    self.problem(f"{c['id']}: {z[1]:.0f} su wide in a {cw:.0f} su step column")
                self.put(c, x0 + s * cw + (cw - z[1]) / 2, yy, z[0])
                yy += z[2] + 10
        for i, s in enumerate(steps):
            self.lay["heads"].append({"x": r1(x0 + i * cw), "y": HEAD_Y, "w": r1(cw), "text": s.get("title", ""), "count": None, "roll": {}})

    # -- timeline
    def timeline(self) -> None:
        parts = sorted(self.parts, key=lambda c: ((c.get("slot") or {}).get("order", 99), self.parts.index(c)))
        n = len(parts)
        axis_y = 560.0
        w = 320
        for _ in range(3):
            x0, x1 = MARGIN + w / 2 + 6, SCENE_W - MARGIN - w / 2 - 6
            step = (x1 - x0) / max(1, n - 1)
            w = int(min(320, 2 * step - GUTTER) // 2 * 2)
        x0, x1 = MARGIN + w / 2 + 6, SCENE_W - MARGIN - w / 2 - 6
        step = (x1 - x0) / max(1, n - 1)
        self.lay["axis"] = {"y": axis_y, "x0": MARGIN, "x1": SCENE_W - MARGIN}
        self.lay["ticks"] = []
        for i, c in enumerate(parts):
            x = x0 + i * step
            above = i % 2 == 0
            sh, bw, bh = size_of(c, "timeline")
            bw = min(bw, w)
            y = axis_y - 74 - bh if above else axis_y + 74
            self.put(c, x - bw / 2, y, sh)
            self.boxes[c["id"]]["w"] = bw
            self.lay["ticks"].append({"id": c["id"], "x": r1(x), "y": axis_y, "text": c.get("badge") or c.get("pill") or "", "above": above})
            self.fixed[c["id"]] = ((x, axis_y), (x, axis_y))

    # -- field
    def field(self) -> None:
        groups = self.sc.get("groups") or []
        gi = {g["id"]: i for i, g in enumerate(groups)}
        per: list[list[dict]] = [[] for _ in groups]
        for c in self.parts:
            i = gi.get((c.get("slot") or {}).get("group"))
            if i is None:
                self.problem(f"{c['id']}: slot.group names no cluster")
            else:
                per[i].append(c)
        area = lambda lst: sum(size_of(c, "field")[1] * size_of(c, "field")[2] for c in lst)
        order = sorted(range(len(groups)), key=lambda i: (-area(per[i]), i))
        shelves: list[list[int]] = [[], []]
        for i in order:
            s = min((0, 1), key=lambda k: (sum(area(per[j]) for j in shelves[k]), k))
            shelves[s].append(i)
        shelves = [sorted(s) for s in shelves if s]
        gap = 20
        sh_h = (self.area_h - gap * (len(shelves) - 1)) / len(shelves)
        self.lay["clusters"] = []
        for si, sh in enumerate(shelves):
            tot = sum(area(per[i]) + 3000 for i in sh)
            x = MARGIN
            for i in sh:
                cw = (SCENE_W - 2 * MARGIN - gap * (len(sh) - 1)) * (area(per[i]) + 3000) / tot
                y = CONTENT_Y + si * (sh_h + gap)
                self.lay["clusters"].append({"id": groups[i]["id"], "title": groups[i].get("title", ""), "x": r1(x), "y": r1(y), "w": r1(cw), "h": r1(sh_h), "count": len(per[i])})
                lst = sorted(per[i], key=lambda c: ((c.get("slot") or {}).get("order", 99), self.parts.index(c)))
                rows: list[list[dict]] = [[]]
                cur = 0.0
                for c in lst:
                    w = size_of(c, "field")[1]
                    if rows[-1] and cur + w > cw - 24:
                        rows.append([])
                        cur = 0.0
                    rows[-1].append(c)
                    cur += w + 12
                rh = [max(size_of(c, "field")[2] for c in r) if r else 0 for r in rows]
                if sum(rh) + 12 * (len(rows) - 1) > sh_h - 52:
                    self.problem(f"cluster {groups[i]['id']}: {len(lst)} tiles do not fit {cw:.0f} x {sh_h:.0f} su")
                yy = y + 44
                for r, hh in zip(rows, rh):
                    rw = sum(size_of(c, "field")[1] for c in r) + 12 * (len(r) - 1)
                    xx = x + (cw - rw) / 2
                    for c in r:
                        _, w, h = size_of(c, "field")
                        self.put(c, xx, yy + (hh - h) / 2, "tile")
                        xx += w + 12
                    yy += hh + 12
                x += cw + gap
        self.vertical_only = True

    # ── links ──
    def route(self) -> None:
        links = self.links()
        recs = []
        for i, l in enumerate(links):
            kind = l.get("kind", "ribbon")
            a, b = self.boxes.get(l.get("from")), self.boxes.get(l.get("to"))
            if kind == "rail":
                recs.append({"i": i, "l": l, "kind": kind})
                continue
            if a is None or b is None:
                continue
            recs.append({"i": i, "l": l, "kind": kind, "a": a, "b": b})
        out: list[dict | None] = [None] * len(links)
        for r in recs:
            if r["kind"] == "rail":
                out[r["i"]] = self.rail_link(r["l"])
        if self.kind == "loop":
            for r in recs:
                if r["kind"] != "rail":
                    out[r["i"]] = self.loop_link(r)
        elif self.kind == "timeline":
            for r in recs:
                if r["kind"] != "rail":
                    out[r["i"]] = self.axis_link(r)
        else:
            self.stacked(recs, out)
        self.lay["links"] = [o for o in out if o]

    def sides(self, a: dict, b: dict) -> tuple[str, str]:
        if self.vertical_only or not (a["x"] + a["w"] + 12 <= b["x"] or b["x"] + b["w"] + 12 <= a["x"]):
            if a["y"] + a["h"] <= b["y"] + 4:
                return "bottom", "top"
            if b["y"] + b["h"] <= a["y"] + 4:
                return "top", "bottom"
            return ("right", "left") if a["x"] <= b["x"] else ("left", "right")
        return ("right", "left") if a["x"] + a["w"] <= b["x"] else ("left", "right")

    def stacked(self, recs: list[dict], out: list) -> None:
        ends: dict[tuple[str, str], list[tuple[dict, str]]] = {}
        for r in recs:
            if r["kind"] == "rail":
                continue
            sa, sb = self.sides(r["a"], r["b"])
            r["sa"], r["sb"] = sa, sb
            ends.setdefault((r["l"]["from"], sa), []).append((r, "a"))
            ends.setdefault((r["l"]["to"], sb), []).append((r, "b"))
        anchor: dict[tuple[int, str], tuple[float, float]] = {}
        thick: dict[tuple[int, str], float] = {}
        for (pid, side), lst in sorted(ends.items()):
            box = self.boxes[pid]
            horiz = side in ("left", "right")
            span = (box["h"] if horiz else box["w"]) - 12
            lst.sort(key=lambda t: self.other_pos(t[0], t[1], horiz) + (t[0]["i"] * 1e-6,))
            th = [thickness(t[0]["l"]) for t in lst]
            tot = sum(th) + 3 * (len(th) - 1)
            f = min(1.0, span / tot, MAX_TRUNK / tot) if tot else 1.0
            th = [max(3.0, t * f) for t in th]
            tot = sum(th) + 3 * (len(th) - 1) * f
            cur = (box["y"] + box["h"] / 2 - tot / 2) if horiz else (box["x"] + box["w"] / 2 - tot / 2)
            for (r, end), t in zip(lst, th):
                mid = cur + t / 2
                cur += t + 3 * f
                if side == "right":
                    p = (box["x"] + box["w"], mid)
                elif side == "left":
                    p = (box["x"], mid)
                elif side == "bottom":
                    p = (mid, box["y"] + box["h"])
                else:
                    p = (mid, box["y"])
                anchor[(r["i"], end)] = p
                thick[(r["i"], end)] = t
        for r in recs:
            if r["kind"] == "rail":
                continue
            pa, pb = anchor[(r["i"], "a")], anchor[(r["i"], "b")]
            horizontal = r["sa"] in ("left", "right")
            pts, mid = curve_points(pa, pb, horizontal)
            out[r["i"]] = self.finish(r, pts, mid, thick[(r["i"], "a")], thick[(r["i"], "b")])

    def other_pos(self, r: dict, end: str, horiz: bool) -> tuple[float]:
        o = r["b"] if end == "a" else r["a"]
        return ((o["y"] + o["h"] / 2) if horiz else (o["x"] + o["w"] / 2),)

    def finish(self, r: dict, pts, mid, w0: float, w1: float) -> dict:
        l = r["l"]
        kind = r["kind"]
        src, dst = self.kid(l["from"]), self.kid(l["to"])
        st = l.get("state") or (eff_state(src) if src else None)
        o: dict[str, Any] = {"i": r["i"], "from": l["from"], "to": l["to"], "kind": kind, "c": path_of(pts),
                             "bead": None, "dur": DOT_SECONDS.get(st or "ok", 0), "s0": eff_state(src) if src else None, "s1": eff_state(dst) if dst else None}
        if kind == "ribbon":
            o["d"] = path_of(ribbon_polygon(pts, w0, w1), True)
            o["w0"], o["w1"] = r1(w0), r1(w1)
        else:
            o["d"] = o["c"]
            o["w0"] = o["w1"] = 2.0
        text = l.get("bead") or ("bolt" if kind == "trigger" else None)
        if text:
            o["bead"] = {"x": r1(mid[0]), "y": r1(mid[1]), "text": text, "glyph": "bolt" if kind == "trigger" else None}
        if kind != "ribbon":
            ex, ey = pts[-1]
            px, py = pts[-2]
            o["arrow"] = {"x": r1(ex), "y": r1(ey), "a": r1(math.degrees(math.atan2(ey - py, ex - px)))}
        return o

    def rail_link(self, l: dict) -> dict | None:
        rail = self.lay.get("rail")
        if not rail:
            return None
        cid = l.get("from")
        members = [h for h in self.lay["heads"] if h.get("id") == cid]
        x = None
        top = CONTENT_Y
        if cid in self.boxes:
            b = self.boxes[cid]
            x, top = b["x"] + b["w"] / 2, b["y"] + b["h"]
        else:
            col = next((i for i, c in enumerate(self.sc.get("cols") or []) if c["id"] == cid), None)
            if col is not None and hasattr(self, "col_span"):
                cx0, cw = self.col_span[col]
                x = cx0 + cw / 2
                bottoms = [b["y"] + b["h"] for c in self.parts if (c.get("slot") or {}).get("col") == cid for b in [self.boxes[c["id"]]]]
                top = max(bottoms) if bottoms else CONTENT_Y
            cl = next((c for c in self.lay.get("clusters", []) if c["id"] == cid), None)
            if cl:
                x, top = cl["x"] + cl["w"] / 2, cl["y"] + cl["h"]
        if x is None:
            return None
        pts = [(x, top + 8), (x, RAIL_Y)]
        o = {"i": -1, "from": cid, "to": "rail", "kind": "rail", "c": path_of(pts), "d": path_of(pts), "w0": 2.0, "w1": 2.0, "dur": 0, "s0": None, "s1": None, "bead": None}
        if l.get("bead"):
            o["bead"] = {"x": r1(x), "y": r1((top + 8 + RAIL_Y) / 2), "text": l["bead"], "glyph": None}
        return o

    def loop_link(self, r: dict) -> dict:
        l = r["l"]
        ta, tb = self.loop_angle.get(l["from"]), self.loop_angle.get(l["to"])
        t = self.lay["track"]
        if ta is None or tb is None:
            pa, pb = clip_to_box(r["a"], (r["b"]["x"], r["b"]["y"])), clip_to_box(r["b"], (r["a"]["x"], r["a"]["y"]))
            pts, mid = curve_points(pa, pb, True)
            return self.finish(r, pts, mid, thickness(l), thickness(l))
        while tb <= ta:
            tb += 2 * math.pi
        d = 0.24
        if tb - ta < 2 * d + 0.05:
            d = (tb - ta) / 4
        a0, a1 = ta + d, tb - d
        pts = [(t["cx"] + t["rx"] * math.cos(a0 + (a1 - a0) * i / SAMPLES), t["cy"] + t["ry"] * math.sin(a0 + (a1 - a0) * i / SAMPLES)) for i in range(SAMPLES + 1)]
        mid = (t["cx"] + t["rx"] * math.cos((a0 + a1) / 2), t["cy"] + t["ry"] * math.sin((a0 + a1) / 2))
        w = thickness(l)
        return self.finish(r, pts, mid, w, w)

    def axis_link(self, r: dict) -> dict:
        l = r["l"]
        (ax, ay), (bx, by) = self.fixed[l["from"]][0], self.fixed[l["to"]][0]
        pts = [(ax + (bx - ax) * i / SAMPLES, ay + (by - ay) * i / SAMPLES) for i in range(SAMPLES + 1)]
        w = thickness(l)
        return self.finish(r, pts, ((ax + bx) / 2, (ay + by) / 2), w, w)

    def field_rails(self) -> None:
        rail = self.lay.get("rail")
        if not rail:
            self.problem("field: a rail is required")
            return
        have = {l["from"] for l in self.lay["links"] if l["kind"] == "rail"}
        for c in self.lay.get("clusters", []):
            if c["id"] in have:
                continue
            x, top = c["x"] + c["w"] / 2, c["y"] + c["h"]
            pts = [(x, top), (x, RAIL_Y)]
            self.lay["links"].append({"i": -1, "from": c["id"], "to": "rail", "kind": "rail", "c": path_of(pts), "d": path_of(pts), "w0": 2.0, "w1": 2.0, "dur": 0, "s0": None, "s1": None, "bead": None})

    # ── legend, ports, checks ──
    def legend(self) -> None:
        lg = self.sc.get("legend")
        if lg is None:
            return
        states = self.node.get("_states") or {}
        used = []
        for c in self.kids:
            s = eff_state(c)
            if s and s not in used:
                used.append(s)
        rows = [{"type": "state", "key": s, "word": (states.get(s) or {}).get("word", s)} for s in STATE_ORDER if s in used]
        kinds = []
        for l in self.links():
            k = l.get("kind", "ribbon")
            if k not in kinds:
                kinds.append(k)
        words = {"ribbon": "carries something", "call": "asks or reads", "trigger": "starts something", "rail": "stands on"}
        rows += [{"type": "line", "key": k, "word": words[k]} for k in ("ribbon", "call", "trigger", "rail") if k in kinds]
        x, y, w = LEGEND_BOX
        self.lay["legend"] = {"x": x, "y": y, "w": w, "read": lg.get("read", ""), "rows": rows[:7]}

    def finish_checks(self) -> None:
        for cid, b in self.boxes.items():
            if b["x"] < MARGIN - 0.5 or b["x"] + b["w"] > SCENE_W - MARGIN + 0.5 or b["y"] < HEAD_Y - 0.5 or b["y"] + b["h"] > SCENE_H - 40 + 0.5:
                self.problem(f"{cid}: box outside the {MARGIN} su margin")
        ids = sorted(self.boxes)
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                p, q = self.boxes[a], self.boxes[b]
                if p["x"] < q["x"] + q["w"] - 0.5 and q["x"] < p["x"] + p["w"] - 0.5 and p["y"] < q["y"] + q["h"] - 0.5 and q["y"] < p["y"] + p["h"] - 0.5:
                    self.problem(f"{a} and {b} overlap")
        for c in self.kids:
            b = self.boxes.get(c["id"])
            if b and b["shape"] in ("card", "card-compact", "hero", "medallion", "step", "tile"):
                n = name_lines(c, b["shape"], b["w"])
                if n > (3 if b["shape"] in ("medallion", "step", "tile") else 2):
                    self.problem(f"{c['id']}: name too long for width {b['w']:.0f} su ({n} lines)")


def layout(node: dict) -> dict:
    """Lay out one container's scene. Returns {boxes: {child id: box}, lay: scene.lay, problems: [...], crossings: (before, after)}."""
    s = Scene(node)
    s.place_rail()
    getattr(s, s.kind)()
    s.route()
    if s.kind == "field":
        s.field_rails()
    s.legend()
    s.finish_checks()
    s.lay["problems"] = s.problems
    for h in s.lay["heads"]:
        h.setdefault("id", None)
    return {"boxes": s.boxes, "lay": s.lay, "problems": s.problems,
            "crossings": (getattr(s, "crossings_before", 0), getattr(s, "crossings_after", 0))}


def contains(node: dict, target: str) -> bool:
    if node.get("id") == target:
        return True
    return any(contains(c, target) for c in node.get("children") or [])


def derive_ports(node: dict, byid: dict[str, dict]) -> None:
    """A link with `via` ends deep inside a child: every scene down that chain gets a port on its left or right edge."""
    sc = node.get("scene")
    if not sc:
        return
    for i, l in enumerate(sc.get("links") or []):
        via = l.get("via") or {}
        for end, other, side in (("from", "to", "right"), ("to", "from", "left")):
            deep = via.get(end)
            if not deep:
                continue
            other_node = byid.get(l.get(other))
            cur = byid.get(l.get(end))
            while cur is not None and cur["id"] != deep:
                hop = next((c for c in cur.get("children") or [] if contains(c, deep)), None)
                if hop is None:
                    break
                lay = (cur.get("scene") or {}).get("lay")
                box = hop.get("lay")
                if lay is not None and box:
                    lay.setdefault("ports", []).append({"link": i, "side": side, "y": r1(box["y"] + box["h"] / 2), "part": hop["id"],
                                                          "px": r1(box["x"] if side == "left" else box["x"] + box["w"]),
                                                          "other": {"id": other_node["id"], "name": other_node.get("name", ""), "icon": other_node.get("icon")} if other_node else None})
                cur = hop
    for c in node.get("children") or []:
        derive_ports(c, byid)


def merge_ports(node: dict, limit: int = 6) -> None:
    lay = (node.get("scene") or {}).get("lay")
    if lay and lay.get("ports"):
        keep: list[dict] = []
        for side in ("left", "right"):
            ps = sorted((p for p in lay["ports"] if p["side"] == side), key=lambda p: (p["y"], p["link"]))
            if len(ps) > limit:
                extra = len(ps) - (limit - 1)
                ps = ps[:limit - 1] + [{"link": -1, "side": side, "y": ps[limit - 1]["y"], "px": ps[limit - 1]["px"], "part": ps[limit - 1]["part"], "other": None, "more": extra}]
            keep += ps
        lay["ports"] = keep
    for c in node.get("children") or []:
        merge_ports(c, limit)


def bake(root: dict, states: dict | None = None) -> None:
    """Fill `lay` on every child, `scene.lay` on every container, and the ports. Idempotent."""
    set_rollup(root)

    def walk(n: dict) -> None:
        sc = n.get("scene")
        if sc:
            n["_states"] = states or {}
            res = layout(n)
            n.pop("_states", None)
            for c in n.get("children") or []:
                b = res["boxes"].get(c["id"])
                if b:
                    c["lay"] = b
            sc["lay"] = res["lay"]
            n["peek"] = [{"icon": c.get("icon"), "state": eff_state(c)} for c in (n.get("children") or [])[:12]]
            for c in n.get("children") or []:
                walk(c)

    walk(root)
    byid: dict[str, dict] = {}

    def index(n: dict) -> None:
        byid[n["id"]] = n
        for c in n.get("children") or []:
            index(c)

    index(root)
    derive_ports(root, byid)
    merge_ports(root)
