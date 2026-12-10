---
name: canvas
description: Show a set of screenshots (an app's screens, every state of a UI, a journey's boards, before and after) as one Figma-like canvas that pans and zooms, with comments pinned on the shots. Use whenever a session would otherwise hand-write an HTML page of screenshots, or when the user says "/canvas", "put the screenshots on a canvas", or asks to see a set of captured screens side by side. Also the Zoomable: a topic explained as connected pictures you zoom into (a system, a repo, a pipeline), driven in a talk with [[go: id]]; use when the user says "zoomable", "depth", or wants to understand a topic by zooming. Only shows; each project keeps its own capture.
argument-hint: "<manifest.json> [--out DIR]"
allowed-tools:
  - Bash
---

# /canvas — screenshots on one canvas

`$SKILL_DIR` is this skill's base directory. Never hand-write a screenshot page: write a
manifest and build it with the viewer, so every canvas pans, zooms, loads and takes comments
the same way.

1. **Write the manifest** next to the images (`canvas.json`). Groups are the chapters or flows,
   in reading order; each board has a stable number (`#board-N` and `#N` links and comments use it), or,
   where each group numbers its boards from 1, a stable `id` as well (`#board-<id>` and comments
   use it), a title, an optional caption, and its shots. Give a shot its size in CSS pixels and, for a
   full-page shot, the window it was taken in (`viewport`): the canvas draws that first screen,
   the click viewer the whole image. The full format is in `webcompanion/canvas/canvas.py` in the webcompanion package.

   ```json
   {
     "title": "Ledger journey", "subtitle": "petros-ledger", "id": "ledger",
     "groups": [{"name": "Overview", "boards": [
       {"number": 1, "title": "Nothing yet", "caption": "A new household, before any bill",
        "shots": [
          {"label": "Desktop", "file": "01-overview.png", "width": 1600, "height": 1000, "viewport": {"width": 1600, "height": 1000}},
          {"label": "Phone", "file": "01-overview.phone.png", "width": 390, "height": 1240, "viewport": {"width": 390, "height": 844}}]}]}],
     "session": {"kind": "journey", "slug": "ledger", "cwd": "/home/me/checkout", "reruns": true},
     "comments": {"canvas": "ledger", "name": "Ledger"}
   }
   ```

   To mark what changed since an earlier capture, give each board a `change` (`changed`,
   `unchanged`, `new`), each shot its `previous` image (and `diff`, the box that differs), and the
   manifest `changes` with `since` and the `removed` boards; the format is in `webcompanion/canvas/canvas.py` in the webcompanion package.
   The page then outlines changed and new boards, adds Changed only (with the count) at the top
   right, and opens a changed shot now, before or side by side. The project does the comparing.

   The page has no bar: the canvas fills the window and the controls float on it. Top left: the
   title, the status and a list of the groups. Top right: Changed only, Claude's state and a ☰
   menu with the rest (Send, Comment, Re-run all, the meta lines, Both/Desktop/Phone,
   100%, the theme). Bottom: zoom and Fit all.

   Leave `session` and `comments` out unless pins on the shots are wanted. With a `session` the
   canvas lives in a webcompanion session (found or made at build, the folder registered as its
   page) and its comments are that session's threads. Its link is the session's page
   (`https://<webcompanion host>/s/<slug>/`), so build it outside `~/Outbox`. `reruns` adds Send, Re-run per group (its `id`) and Re-run all, for a
   canvas a Claude session answers (`/journey`). Send keeps the comments as one batch until a
   session is attached; Claude's pill says whether one is, and how to attach one. Never reuse another canvas's `canvas` id.

2. **Check and build** (Pillow makes the thumbnails):

   ```bash
   uv run -q --with "webcompanion>=1.3" webcompanion-canvas check canvas.json
   uv run -q --with "webcompanion>=1.3" webcompanion-canvas build canvas.json --out ~/Outbox/<name>
   ```

   `--out` gets `index.html`, the images and `thumbs/`. Without it, the manifest's folder does.

3. **Share** the folder's page: `@devdomains share` on the first build. A later build goes to the
   same `~/Outbox/<name>` folder, so the link stays the same; never share it again under a new name.

**Semantic zoom (nodes).** For something that is not screenshots (a pipeline, a funnel, an architecture), the manifest has
`nodes` instead of `groups`: frames, cards and edges placed in world pixels. Each card has three faces and the zoom picks one,
cross-fading as it passes `nodes.levels`: the glance (its picture, name, state and one line, kept readable when zoomed out), the
card (link chips with the GitHub, workflow or pull-request mark, the trigger with its glyph, a figure, the owner as a badge), and
the depth (the same beside code panels, secrets as tokens, open items as status rows). Edges are lines or ribbons that narrow
into one stream, with dots that travel along them; `variants` add a Today and Target toggle. Chips, rows and panels link out
(`https://`, in a new tab) or to another card (`#id` zooms there); a click on a card zooms to it and a second click to its code.
The page only draws: write a generator that fills the manifest from the source of truth, pictures as data URIs (`icons get <ref>
--as data-uri`, one family) and code as lines of `[text, colour]` tokens painted by Shiki (`tools/shiki`, GitHub Dark Default),
so the canvas is rebuilt rather than maintained. The format is in `webcompanion/canvas/canvas.py` in the webcompanion package, and the real-browser check is
`uv run -q --with "webcompanion>=1.3" --with playwright webcompanion-canvas nodes-check PAGE --wide NODE_ID`.

## Zoomable: explain a topic that has depth

Use when someone wants to understand a topic (a system, a repo, a pipeline, a process) by zooming: the first view is one connected
picture of the whole, and each part opens, in place, into its own picture, down to a leaf that holds the proof. In a talk the
driver flies the camera with `[[go: id]]`. Write `depth.format: 2`; never start a format 1 outline.

**The lesson (10 December 2026).** An outline of claims drawn as cards of text was rejected as "a lazy layout of text structured in
cards, no coherent presentation of an idea"; a funnel whose top level shows the whole flow as connected components worked. So
every level is a connected picture (a flow, hub, stack, loop, lanes or timeline, chosen by the verb that joins its parts), each
part is an icon, a noun, a state and one line, every link says what travels on it, and paragraphs, code and tables live only on a
leaf's plate. Pictures first, text last.

1. Model the topic from its source: components, relations with what travels on each, where each fact was read.
2. Edit each scene: its kind, columns with counts, slots, one hero, a rail, the links that tell the story, a one-line caption.
3. Generate the manifest from the model with a script (words, icons from `icons get --as data-uri`, ids checked against a lock).
4. `webcompanion-canvas check` to 0 errors, build, then `tools/depth_check.py --text-hidden` (each scene must still show its kind with the
   words hidden), `tools/depth_e2e_check.py`, and look yourself at the root and two deep scenes at 1440 and 390 px.

```bash
uv run -q --with "webcompanion>=1.3" webcompanion-canvas check zoomable.json
uv run -q --with "webcompanion>=1.3" webcompanion-canvas build zoomable.json --out ~/Outbox/<name>
uv run -q --script "$SKILL_DIR/../../tools/depth_check.py" ~/Outbox/<name>/index.html --from DEEP-A --to DEEP-B --text-hidden
```

The twelve rules, the steps and the acceptance list are in `$SKILL_DIR/references/depth.md`; the exact format is
`$SKILL_DIR/references/depth-contract.md` section 3b, and `tests/fixtures/scene-mini.json` is a small valid one. In a talk,
`[[show depth: path/zoomable.json | Title]]` shows the page and `[[go: id]]` flies to a part (`[[go: all]]` is the whole). A
private topic's generator, manifest and page stay in its own project, never here.

The page: one surface for every board at one size, 4 to 6 to a line under each group's title;
two fingers or the wheel pan, a pinch or Ctrl + wheel zooms round the pointer, Fit all and 100 %
are buttons, the view is remembered, a toggle shows one shot label alone. A click on a shot opens
nothing; a tall shot shows its first screen, marked with an arrow. A project that cannot reach this repo vendors the empty page from
`uv run -q --with "webcompanion>=1.3" webcompanion-canvas template -o viewer.html` and puts its data in itself.
