---
name: canvas
description: Show a set of screenshots (an app's screens, every state of a UI, a journey's boards, before and after) as one Figma-like canvas that pans and zooms, with comments pinned on the shots. Use whenever a session would otherwise hand-write an HTML page of screenshots, or when the user says "/canvas", "put the screenshots on a canvas", "/canvas attach <slug>" (attach this session to a canvas and answer the comments its person sends), or asks to see a set of captured screens side by side. Also the Zoomable: a topic explained as connected pictures you zoom into (a system, a repo, a pipeline), driven in a talk with [[go: id]]; use when the user says "zoomable", "depth", or wants to understand a topic by zooming. Only shows; each project keeps its own capture.
argument-hint: "<manifest.json> [--out DIR] | attach [<slug>]"
allowed-tools:
  - Bash
  - Monitor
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

   A full-page shot (taller than its `viewport`) can be drawn two ways, and the toolbar has a
   switch between them: **First screen** (cut at the window's height, a ↓ opens the rest) and
   **Whole page** (the whole image, so a board is as tall as its longest shot and every comment's
   pin shows). The manifest's `"fit": "page"` starts the canvas in Whole page, `"screen"` (the
   default) in First screen; the person's pick is kept. Use `"page"` for long pages someone
   reviews and comments on.

   The page has no bar: the canvas fills the window and the controls float on it. Top left: the
   title, the status and a list of the groups. Top right: Changed only, Claude's state and a ☰
   menu with the rest (Send, Comment, Re-run all, the meta lines, Both/Desktop/Phone,
   100%, the theme). Bottom: zoom and Fit all.

   Leave `session` and `comments` out unless pins on the shots are wanted. With a `session` the
   canvas lives in a webcompanion session (found or made at build, the folder registered as its
   page) and its comments are that session's threads. Its link is the session's page
   (`https://<webcompanion host>/s/<slug>/`), so build it outside `~/Outbox`. Comments and Send come
   with the session; Send keeps the comments as one batch until a Claude session is attached, and
   Claude's pill says whether one is and the command that attaches one: `session.attach`, else
   `/journey <slug>` for kind `journey` and `/canvas attach <slug>` for any other kind. Use kind
   `canvas` unless the canvas is an app's journey. `reruns` adds Re-run per group (its `id`) and
   Re-run all, for a canvas whose boards a command can capture again (a journey). Never reuse
   another canvas's `canvas` id or slug.

   **A question to choose from.** When the canvas asks the person to pick one of a few designs,
   give one group a `question` (the one question, such as "Which drawer should Talk use?") and
   `options` (each `{"id", "name", "why"}`, the why one line; `"now": true` marks today's look,
   drawn first and not pickable). Each board of that group names its `option` and its `row` (the
   state it shows, such as `closed` or `typing`). The page draws a compare grid: one column per
   option with its name, why and a Pick button, and the boards of one row side by side. A pick is
   an ordinary comment on the column's first board, `Picked “<name>” for: <question>` with the
   person's note under it, so Send, `pending` and the reply work as for any comment; one pick a
   question. One question per group, one decision per canvas: a canvas that mixes a question
   with other groups makes the person guess what to choose. A group without `question` draws as
   before.

2. **Check and build** (Pillow makes the thumbnails):

   ```bash
   uv run -q --with "webcompanion>=1.7.1" webcompanion-canvas check canvas.json
   uv run -q --with "webcompanion>=1.7.1" webcompanion-canvas build canvas.json --out ~/Outbox/<name>
   ```

   `--out` gets `index.html`, the images and `thumbs/`. Without it, the manifest's folder does.

3. **Share** the folder's page: `@devdomains share` on the first build. A later build goes to the
   same `~/Outbox/<name>` folder, so the link stays the same; never share it again under a new name.

4. **Only the latest drafts** (12 December 2026). A mock-up canvas shows the current design and
   nothing else. When a review changes a screen, its new board replaces the old one: no "first
   draft" group and no earlier version kept beside it, unless the person asks to compare. Delete the
   replaced images and empty `--out` before the build, so no stale file stays behind the link. "I
   would prefer that we kept only the final drafts and mockups and not history."

## `/canvas attach <slug>` — answer what the person sends

Any canvas built with a `session` can be answered by the Claude Code session the person attaches;
`/journey` is the same thing for an app's journey canvas, plus Re-run. `C` below is
`uv run -q --with "webcompanion>=1.7.1" webcompanion-canvas`; every command prints JSON.

- `/canvas attach` with no slug: `C list` (each canvas built on this machine, who is attached, batches
  waiting, its link) and ask nothing more.
- `/canvas attach <slug>`:
  1. `C attach <slug>`: this session answers the canvas from now on (its id comes from
     `CLAUDE_CODE_SESSION_ID`). `previous` set: another session was attached; its watch ends by itself.
  2. Arm the watch with the `Monitor` tool (`ToolSearch` `select:Monitor` if needed): `command`
     `C watch <slug>`, `description` `canvas-wait <slug>`, `timeout_ms` `1800000`. When its time runs
     out, arm it again at once; when it ends with `CANVAS_SUPERSEDED`, do not: another session is
     attached now (say so in one line).
  3. `C pending <slug>`: the `events` not acked, the `batches` waiting (oldest first, each comment in
     full with its board, point, thread and image files) and `not_sent` (comments not sent yet: leave
     them). Ack each `comments` event (`C ack <slug> <event id>`), then handle every batch.
  4. Give the person the link and what waits, in a few lines, and end the turn: the watch brings the
     next Send.
- **A watch event** starts `WEBCOMPANION_EVENT ... event_id=<id>`: a doorbell only. `C event <slug> <id>`
  reads it. `comments` (a Send): `C ack <slug> <id>` at once, then `C pending <slug>` and handle each batch.
  Anything else: ack it and do nothing. `WEBCOMPANION_FINISHED` or `WEBCOMPANION_CANCELLED`: the session
  was ended by hand; build the canvas again, then attach and arm the watch again.
- **A batch** is one piece of work, never one task per comment. Read every comment, its thread and
  **every image** at its point (fractions across and down). Group the comments by what they are
  about, show the person the groups (send time, comment numbers, boards, one line each), answer pure
  questions in their threads (`C reply <slug> <comment id> -` with the text on stdin), and do the rest
  as the canvas's purpose says: a design review becomes a mock-up the person is shown, a set of
  changes becomes one Lungo plan. Then reply once on every comment you acted on, one or two plain
  lines naming what you did; a replied comment leaves the batch.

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
`uv run -q --with "webcompanion>=1.7.1" --with playwright webcompanion-canvas nodes-check PAGE --wide NODE_ID`.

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
uv run -q --with "webcompanion>=1.7.1" webcompanion-canvas check zoomable.json
uv run -q --with "webcompanion>=1.7.1" webcompanion-canvas build zoomable.json --out ~/Outbox/<name>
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
`uv run -q --with "webcompanion>=1.7.1" webcompanion-canvas template -o viewer.html` and puts its data in itself.
