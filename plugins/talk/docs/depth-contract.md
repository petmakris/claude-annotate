# Depth documents: the shared contract

The spec the three batches (canvas engine, talk and stage, skill text) share. `SK` = `skills`. Where the code and
this text disagree, the code wins. The canvas engine has since moved into the webcompanion package: `DEPTH_TONES`,
`NODE_ID`, `walk`, `outline_index`, `check_depth` and `prepare` are in its `canvas/depth.py`, the format 2 code in
`canvas/depth_v2.py`, and `canvas.py` and the `canvas-*.js` and `.css` files are in the package's `canvas/` folder.
`skills/canvas/tests/fixtures/depth-mini.json` is the invented example every batch tests against. File and line
references below (`canvas.py:226-230`, `canvas-nodes.js:25-50` and the like) are those of the design's first read of the
code, in the old `skills/canvas` and `skills/talk` folders, at `3a75c4a`; they have moved, so find a name by searching for it.

Step 0 deviations from the design: none in the format. `outline_index` rows are `{id, title, summary, parent, depth,
leaf, tone}`, with `tone` defaulting to `neutral`; `walk` is iterative, preorder, and yields `(node, parent_id, depth)`.

## What the engine (batch A) settled while building it

Where the engine differs from the design's text; the code wins.

- **Validator.** `depth.check_depth` also refuses a field a node or block does not have (`x`, `y`, `w`, `h`, `levels`,
  `scale` say "canvas lays out"). `src` is allowed on `text`, `bullets` and `svg` as well as on `figure`, `table` and
  `status`, and a block of those kinds that has a `src` proves a leaf (the design's own example has a
  `bullets` leaf with a `src`). `depth.warnings(m)` holds the two warnings of 3.4; `webcompanion-canvas check` prints them
  to stderr after `ok`.
- **Page data.** `prepare` removes only `from.repo`; the rest of `from` stays in `DATA.depth` and the page ignores it.
- **Sizes.** Code is 20 px (not 22) so that a 70-character line fits one row in a panel that bleeds 24 px past the
  text column; every text in a frame is 20 px or more, so a leaf opens at `12 / its smallest font`, and no text is ever
  under 12 px at the scale it appears.
- **Layout.** A container's children share one scale `k` (a grid, one to four columns, one to two in portrait, never
  under `k = 0.2` for more than one column) and a row is as tall as its tallest child: every frame in a row is
  stretched to the row. A last short row is centred. A frame takes the window's shape (10 December 2026): its width is
  1000 units for a squarish window and grows with the window's width over height up to 1600 (`frameWidth`), so the same
  type is smaller against a wide frame and the frame is as wide as the window; the columns are chosen for the aspect
  of the window (height over width, too tall costing twice what too short does) and so that the children are not left
  under 0.2 on screen once the frame is fitted. Portrait (a phone) is 520 wide at an aspect of 1.7. A long title or
  summary stops at 1180 units and prose at 1040, so a wide frame has no line the eye cannot follow.
- **Cards.** A frame that is not open is a card: its kicker, title and summary are drawn larger than natural (CSS
  `zoom` by `--bt`, `--bk`, `--bs`) so that the title reads at 14.5 px and the summary at 12 px however small the card
  is, never smaller than natural and at most 2.4 and 2.8 times larger; a card shows only what fits (summary first,
  then title, else a silhouette) and, with room, the titles of its children one line each, else a pip per child in
  the child's tone. A card is open from `open_s`, which for a container is where its children would read as cards
  themselves; below that its children are not drawn. So whatever is in focus, its children's titles read and their
  children are silhouettes or nothing. An open container's own header and band fade away between screen scales 1.5 and
  2.6 as a descendant fills the window.
- **Drawn frames.** A frame draws its children only while it is open, breadth first, at most 72 frames
  in all, so a tree of any depth never costs more than that; a frame wider than six windows (a CSS scale of about 9)
  draws no face and leaves the drawing to its children. This is what keeps every CSS number under 1e5 and every scale
  under 10 (`tools/depth_check.py` checks it during a flight, measuring a card's text with its zoom).
- **Framing.** `read` puts a frame at `max(fit, 1.1 * open_s / S)`; a frame that does not fit one axis is anchored
  at that axis's start with a pad and centred on the other (not top-left on both). The zoom range is half of the root
  fitted at 90 % up to a leaf at four times its natural size.
- **Camera API.** `go` rejects when a hand or another `go` takes the camera; `animate: false` cuts. `out` goes to the
  parent of `reading()`. A standalone page writes `#node-<id>` to the address after a `go`; an embedded one never writes
  history and never saves or restores its view. `u` goes out one layer, Shift+0 reads the layer, Enter on a focused frame
  opens it.
- **Page hooks added to canvas-page.js.** `hooks.range`, `hooks.path` and `hooks.user`; `animateTo(view, ms, done)` calls
  `done(true)` on arrival and `done(false)` when `stopAnim` cancels it; `stopAnim(true)` (the wheel, a press) is what
  reaches `hooks.user`.

---

## 3. The data format

### 3.1 Manifest

```
{
  "id": "pmp195-review",                         // required for the page's storage keys
  "title": "A house tour: what is sound and what is not",
  "subtitle": "...",                             // optional, as canvas has today
  "depth": {
    "root": <node>,
    "start": "<node id>"                         // optional: the id the page opens at; default the root, fitted
  }
}
```

`depth` excludes `groups` (non-empty), `nodes`, `session` and `comments` (v1 error with the text "depth: not supported with ..."). `check` today demands `groups` unless `nodes` exists (`canvas.py:226-230`); it gains a third case.

### 3.2 Node (authored)

| Field | Rule |
|---|---|
| `id` | Required. `^[a-z0-9][a-z0-9-]{0,63}$`. Unique across the tree. Also not equal to `all`. |
| `title` | Required. A sentence that states the claim. At most 100 characters. |
| `summary` | Required. The node's whole content at its altitude. At most 200 characters. Not equal to its title and not equal to a sibling's summary. |
| `tone` | Leaves only: `real`, `withdrawn`, `ok`, `ready`, `open`, `neutral` (default). Shown as colour plus a word. Mapping to the existing state classes of `canvas-nodes.css:15-21`: real = bad, withdrawn = idle, ok = ok, ready = ready, open = warn with a dashed outline, neutral = none. |
| `glyph` | Optional. A name in the `GLYPHS` set (`canvas-nodes.js:25-50`). |
| `refs` | Optional list of node ids this node depends on. Shown as chips that fly to the target. No drawn curves in format 1 (format 2 draws every link: section 3b). |
| `body` | Optional list of blocks. Allowed on a container too (see 3.3). |
| `children` | Absent, or 2 to 7 nodes. One child is an error ("merge it into the parent"). Depth of the tree at most 7. |

Forbidden anywhere in the outline: `x`, `y`, `w`, `h`, `levels`, `scale`. The error says "canvas lays out".

### 3.3 Blocks (`body[]`)

| kind | fields | notes |
|---|---|---|
| `text` | `text` | at most 400 characters |
| `bullets` | `items[]` | at most 6, each at most 140 characters |
| `code` | `title`, `lang`, `start`, `lines[]`, `href`, `note?`, `from?` | `lines` is the existing token form: `[[text, "#hex"], ...]` or `{"t": [[text,"#hex"]...], "hl": true}`; validated by the existing `_code_problems` (`canvas.py:349-372`). A line of up to 70 characters fits one row at the code font; a longer line wraps onto a second row (a warning above 70, an error above 140). `from` is `{"repo","ref","path","start","end"}`, read by `tools/depth_code.py` only and dropped from the page data. |
| `chips` | `items[]` of `{kind, label, href, sub?}` | `kind` in `CHIP_KINDS` (`canvas.py:156`), `href` https or `#id` |
| `status` | `rows[]` of `{label, tone, note?}` | `tone` in `STATE_TONES` (the existing state vocabulary) |
| `table` | `cols[]`, `rows[][]` | at most 8 rows and 4 columns; a cell is a string or `{"t", "to"?: node id}` |
| `figure` | `value`, `unit?`, `line?`, `src` | `value` may be `"Not measured"` |
| `quote` | `text`, `who`, `date`, `href` | `href` is required and must be https. Text is verbatim. |
| `svg` | `svg`, `alt` | a pre-rendered `tools/vz.py` diagram. Must start with `<svg`, contain no `<script`, no `on*=` attribute, and be at most 60 KB. |

A node with both `body` and `children` (a container with an overview): the body renders as a band between the header and the child grid, at the leaf's block sizes. At most one overview block on a container (error otherwise).

### 3.4 What `check_depth` enforces (errors unless stated)

Duplicate or invalid ids; unknown keys in the forbidden list; length budgets; fan-out and depth; a tone on a container; `refs` and `to` that name no node; unknown block kinds or fields; a `quote` with no https `href`; a `code` block with no `lines`; an `svg` that fails its test; a summary equal to a title or to a sibling's. **Every leaf is proved**: it holds a `code`, a `quote`, a `chips` with at least one https link, or a `figure`, `table` or `status` whose `src` (a string naming where it was read) is set; the exception is a leaf with tone `open`, which must say in its summary what is missing. Warnings: a container with more than six children, a leaf with more than four blocks.

### 3.5 What `prepare()` adds before the page gets the data (Python, tested)

For each node: `parent`, `depth`, `leaf`, and `rollup: {"tone", "open"}`, where `open` is the number of descendant leaves with tone `open`. The tone of a container is the worst of its descendants' tones in the order `open > real > ready > ok > withdrawn > neutral`. `from.repo` is removed. The result is `DATA.depth` (`data_for` at `canvas.py:633-634` gains `data["depth"] = depth.prepare(m["depth"])`, and `data["groups"]` stays `[]`; comments are not carried).


Worked example: see `skills/canvas/tests/fixtures/depth-mini.json` (invented, 9 nodes, 4 layers).

---

## 3b. The scene format (`depth.format: 2`)

Format 1 (above) is an outline of cards: the page lays the children out as a grid. Format 2 draws every level as a **picture of one idea**: a flow, a hub, a stack, a loop, lanes, a timeline. A part has a name, an icon, a state and one short line; the relations between parts are drawn as ribbons, calls and triggers with beads on them; zooming into a part opens ITS picture in place. Text is one short line per part; paragraphs, code and tables live only on a leaf's plate. `depth.format` absent (or 1) means format 1, untouched. A document is one or the other, never both.

```
depth = { format: 2, root: Node, start?: id, icons: { key: "data:image/..;base64,.." }, states?: { ok|ready|warn|bad|idle: { word } } }
Node  = { id, name, line?, say?, icon?, shape?, state?, pill?, badge?, count?, slot?, n?, opens?, scene?, children?, plate? }
Scene = { kind: flow|hub|stack|loop|lanes|timeline|field, caption?, cols?, lanes?, steps?, bands?, groups?, rail?, links, legend? }
Link  = { from, to, kind: ribbon|call|trigger|rail, bead?, weight?: 1..6, state?, via?: { from?, to? } }
Plate = { caption?, blocks: [1..3 blocks, one of them the proof] }   // the v1 blocks plus `ref` and `tree`
```

- **Names, not sentences.** `name` is a noun (28 characters; an identifier such as `knowledge-funnel.yml` 40, wrapped at `-`, `_`, `/`; none of is, are, was, were, has, have; never a sentence or "steps 3 to 6"). `line` 48, `pill` 22, `badge` 6 (mono), `say` 200 (the claim: talk and stage read it as the summary). `outline_index` returns `title = name`, `summary = say or line`, `tone` from `state`, and leaves out aliases.
- **A node is a container (a `scene` and 2 to 28 `children`), a leaf (a `plate`), or an alias (`opens: <id>`, drawn with a corner arrow, a click or a `[[go]]` lands on the owner).** Depth is at most 8 layers.
- **Nobody writes x or y.** `x y w h levels scale lay` are refused: `scene_layout.py` places every part at build time in a 1600 x 1000 space (su): flow (at most 5 sub-columns, ribbons merged into trunks of at most 48, a barycentre sweep against crossings), hub (one `hero` centred, parts on two arcs), stack (2 to 5 bands), loop (3 to 8 parts on an ellipse, the last linked back to the first), lanes (2 to 5 lanes, 3 to 7 steps), timeline (stations alternate about an axis), field (clusters of tiles sized by `slot.weight`, a rail required, level 2 or deeper, at most 4 in a document: the last resort). `slot` holds only what the parent's kind reads: `col row lane step band group side order weight`.
- **Every part is connected.** In every kind but `field` each part is touched by a link or stands in the `rail`; a flow has no ribbon running right to left and is never a pure chain of more than 5; a hub's links all touch its hero; a stack's bands are linked to their neighbours; a lanes scene has a link that crosses lanes.
- **Shapes.** `card` 320 wide and as tall as its words (88 and up; in a column narrower than 270 it stands up, the picture over the words), `card-compact` (76 and up, no line), `hero` 320 x 236, `medallion` 132 wide (a disc, the name under it), `step` (a disc), `tile` (by weight; a field shrinks all its tiles together until its clusters fit), `bead`. A scene holds at most 12 heavy parts (card, hero) and 22 light ones (a field up to 64 tiles), at most 18 links, at most 140 words in view (a scene over 140 words drops lines, never the picture). Two heavy parts or medallions of one scene never share an icon.
- **Cross-level links.** A link lives on the lowest common scene and may carry `via: { from?, to? }` naming a deep id; `prepare` derives a port on the frame edge of every scene down that chain (left for incoming, right for outgoing; more than six merge into "+N"). A click on a port flies to the other end.
- **Faces by size on screen.** The card of a part is a dot (under 28 px), a token (icon), a label (icon and name), a glance (icon, name, pill, line) and, from 520 px wide, opens into its scene (smoothstep 520 to 760 px) or plate. A container's face shows a peek of its children (a hero shows their icons, others a row of state dots). Only the part under the centre of the view opens among equally big siblings; a scene wider than the window fades its own furniture as the one inside takes over.
- **Dots are state.** `ok` 2.4 s a cycle, `ready` 5.6 s, anything else stands still; they stop while the view moves and under `prefers-reduced-motion`; at most 40 animated paths. A trigger is a bolt bead and a pulse, never dashed.
- **What the layout does so the author need not** (polish, 10 December 2026). A flow's columns are 224 su wide with 90 su between them at five columns and up to 320 with 120 below that, so a labelled bead has room; a bead wider than the free run at its point is a check error that says how many characters fit, and two beads never lie on each other (the later one slides along its curve, then steps off it). A column too full turns its cards compact before anything is reported, and so does a column whose joined neighbours would have under 26 su between them. A scene with one or two parts a column draws its cards large (`lay.v: "poster big"`: a 96 su picture over the words). A link that skips a column takes that column's nearest gap, level, and never runs under a part it does not touch; a link meets a medallion on its disc. A long identifier (`lay.id`) is set smaller and breaks after `_ - / .`. A field tries one to four shelves and shrinks all its tiles together (`lay.k`, down to 0.56) until every cluster holds its own and is at least as wide as its title; only the bottom shelf draws a line to the rail. The rail's title sits on its top edge, so nine members fit. A part with `n` shows the number where its picture would be and needs no icon; a tile shows a pill only when one is written on it. Captions run to 160 characters on two lines; a field may hold 320 words, any other scene 140, counting only the words in view (a line only on a card or a hero). The legend sits in the header band (960, 22, 580 wide) and must end above the column headers. The root frame carries no rollup pill and no state strip, and a column header shows its states only from four parts up.
- **Polish, round 2** (10 December 2026). A link that runs back (right to left) takes the gaps of the columns it skips, as a forward one does. A column title wider than its column (about 10.6 su a character, plus its count) is a check error. The line from a part to its port runs level to the frame's edge; where another part stands in its way only a stub at the edge is drawn (`px` is then 44 su from that edge). A tile's words are set in the parent's units, so a tile that shrank to fit its field keeps a 12 to 15 su name over two or three lines and its picture gives way; a tile shows its name from about 63 px wide on screen and carries no pill. Beside a part that is open, its big neighbours are drawn as quiet cards (`aside`) wherever they do not lie under the open frame, so a half-width leaf keeps its surroundings. A name breaks after `_ - /`, never after a dot.
- **Baked data** (`prepare`, deterministic): `lay {x,y,w,h,shape}` on each child, `scene.lay {heads, legend, rail, bands, lanes, clusters, axis, ticks, track, links:[{from,to,kind,c,d,w0,w1,s0,s1,dur,bead,arrow}], ports}`, `peek`, `rollup {state, n}`.
- **Check.** `webcompanion-canvas check` runs `check_depth` (`depth_v2.py`) including the layout's capacity and margins. `tools/depth_check.py PAGE --from A --to B` detects a format 2 page and checks it as pictures (connections, words, images, text size, animated paths, text-to-picture area, the root's first view) at 1440 x 900 and 390 x 844, light and dark; `--sample N`, `--text-hidden`.
- **Talk and stage** are unchanged: `[[show depth: file]]` and `[[go: id]]` use `outline_index`; the protocol messages are the same.

## 5. The camera API and its messages (the page)

`window.canvasDepth`:

```
view()                       -> { cx, cy, Z, x, y, z }
nodes()                      -> [{ id, parent, title, depth, tone, leaf }]       // authored nodes only
reading()                    -> id | null     // the deepest node under the centre whose s >= 0.4
focus()                      -> [id, ...]     // path root -> reading()
go(target, opts)             -> Promise       // resolves on arrival; rejects on cancel
     target: id | [id, id, ...]        (several: fit their union)   |  'out'   (parent of reading())
     opts:   { framing: 'read' | 'fit', animate: true, ms }
out()                        -> go('out')
on(event, fn)                // 'arrived' | 'user' | 'ready'
setView({ x, y, z })         -> bool          // webcompanion 1.7.0: cut to a view view() gave, clamped; no depth:user
parts(leafId?)               -> [{ id: 'LEAF/PART', leaf, part, title }]    // 1.7.0: the regions of screen blocks
```

**A screen inside the picture** (webcompanion 1.7.0). A leaf's plate (or a format 1 body) may hold
`{kind: "screen", src, alt, parts: [{id, x, y, w, h, title}]}`: a real screenshot (a `data:` URI or an image file
beside the manifest, inlined by the build) with up to 12 named regions in image pixels. The page draws each region as
`.dn-region-part[data-id="LEAF/PART"]`; a screen proves its leaf. Talk's stage lists the regions as nodes `LEAF/PART`
under their leaf, so `[[spot: signin/email]]`, `[[trace]]` and `[[find]]` ring a region; a camera cue at a region
goes to its leaf. When the same depth board is shown again with more parts, the stage keeps the view with `view()` and
puts it back with `setView` after `depth:ready`, and rings the new parts once ("grows in place").

Framing: `fit` fits the node's box at 90% of the usable area. `read` (default for one id) is `max(fit, 1.1 · open_s / S)`; if the node then does not fit the window, it is anchored at its top left with a pad (12 px narrow, 24 px wide), as `viewOf` does for a wide card (`canvas-nodes.js:314-323`). The root always uses `fit`. An unknown id: `go` resolves false and posts `depth:missing`.

### 5.1 Messages (stage and page, same origin only)

| direction | message | when |
|---|---|---|
| stage to page | `{ type: 'depth:camera', seq, nodes: [id, ...], framing?, animate }` | a camera cue, a re-send |
| page to stage | `{ type: 'depth:ready', nodes: [{id, parent, title}] }` | once the layout is made; and again after a layout-class flip |
| page to stage | `{ type: 'depth:arrived', seq, nodes }` | a flight ends or a cut lands (only the newest `seq`) |
| page to stage | `{ type: 'depth:missing', seq, id }` | an id the page does not have |
| page to stage | `{ type: 'depth:user' }` | first wheel, drag, pinch, key or button after any programmed move |

The page listener is installed only if `window.parent !== window`, and accepts only `e.source === window.parent && e.origin === location.origin`. It posts with `targetOrigin = location.origin`. A new `depth:camera` while a flight runs retargets from the current view. A hash change `#node-<id>` still works as the fallback and for standalone deep links (`canvas-page.js:637`, `canvas-nodes.js:344`; depth installs its own `hooks.go` with the same regex). Names avoid `stage:zoom` (`stage.js:1870`), `[[focus]]` and `deeper`.

---

## 6. Python side of the format (`SK/canvas/depth.py`)

```
DEPTH_TONES   = ("real", "withdrawn", "ok", "ready", "open", "neutral")
NODE_ID       = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
walk(root)    -> yields (node, parent_id | None, depth) in preorder
outline_index(root) -> [{"id", "title", "summary", "parent", "depth", "leaf", "tone"}]   # authored nodes, preorder
check_depth(m: dict) -> list[str]        # errors as canvas.check does, "depth.root.children[1].title: ..."
prepare(depth: dict) -> dict             # section 3.5
```

Changes in `canvas.py`: `SCRIPTS` (`:139`) adds `canvas-depth-math.js`; `CLOSURE` (`:140`) becomes `page, session, comments, blocks, depth, nodes` (nodes stays last, `tests/test_canvas_nodes.py:110`); `template()` css tuple (`:165`) adds `canvas-depth.css`; `check` (`:224-230`) calls `check_depth` and accepts `depth` in place of `groups`; `data_for` (`:633-634`) adds `depth`. `webcompanion-canvas` (`:41-52`) gains `outline MANIFEST [--tree | --index]`, which prints `id | depth | tone | title | summary` (the talk model reads it) or an indented tree with the roll-up.

---

## 7. Talk: the board, the tag, the compile (`SK/talk/talk.py`)

### 7.1 Tag grammar

```
[[show depth: tasks/house-tour/depth.json | House tour in layers]]      one-line tag; the manifest is a file under --code
[[go: oven-door]]                                                the board named last, or the one holding the id
[[go: oven-door, oven-fan]]                                   the camera fits both
[[go: all]]                                                             the root: the whole document
[[go House tour in layers: pantry]]                                       board named; the id list follows the LAST colon
[[point: node oven-door]]                                        works too, unchanged
[[spot: oven-door | The door | It seals at 200 degrees.]]       rings the node and dims the rest; the balloon is optional
[[trace: kitchen > oven > oven-door]]                            a light runs node to node
[[find: Which part keeps the heat in? | oven-door | hint]]       the reader taps the node; ends the answer
```

spot, trace and find are not depth-only: they work on every board `[[point]]` reaches, and compile into a frame whose
`focus` is the keys and whose `att` tells the stage how to draw them (`plugins/talk/skills/stage/SKILL.md`). On a depth
board the camera moves for them only when a part is not in view; put a `[[go]]` before them to choose the framing.

Only a tag moves the camera. A refused id is a problem line with the nearest ids: `go not shown: no node "oven-doo" in "House tour in layers"; nearest: oven-door, oven-fan, oven`. The frame cue is dropped, so no camera cue exists for it.

