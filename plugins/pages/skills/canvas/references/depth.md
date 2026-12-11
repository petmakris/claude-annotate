# Zoomable: explain a topic as pictures you zoom into

The reader opens one picture of the whole topic and zooms into any part of it; each part opens, in place, into its own picture,
down to a leaf that holds the proof. In a talk the driver flies the camera to a part with `[[go: id]]`. This file is the author's
guide and the lessons it was built from; the exact data format is [depth-contract.md](depth-contract.md) section 3b, and
`tests/fixtures/scene-mini.json` is a small valid document (an invented roastery).

## The lesson (10 December 2026)

Two pages were set side by side.

- **What failed**: an outline of claims, drawn as cards of text inside cards (format 1). Measured on its first view: no picture,
  no line between two cards, 362 words, titles of 9 to 14 words. The owner: "a lazy layout of text structured in cards, no coherent
  presentation of an idea." Every layer above the leaves was a table of contents with borders.
- **What worked**: a funnel whose top level shows the whole flow at once, as components joined by ribbons that merge into one hub,
  each with an icon, a name, a state and one line. Position carries the meaning: left to right is the order things happen. It
  stopped working one zoom in, where each card became tiles of text again.

So the rule is: **every level is drawn as well as the top one**, a connected picture of one idea, and text is the last resort.
Write format 2. Format 1 stays in the engine only for documents already written in it; never start a new one.

## The rules

1. **Picture first, text last.** A view holds icons, names, pills, one-liners, counts and the lines between parts. Paragraphs,
   code, tables and quotes live only on a leaf's plate.
2. **The root shows the whole system.** The first view is one connected flow (or a hub, stack, loop or lanes), never a grid,
   never a `field`. Someone who stops there has still seen how it works.
3. **Pick the scene kind by the verb that joins the parts.** feeds or becomes: `flow`. serves or is asked by: `hub`. stands on:
   `stack`. then, again: `loop`. hands to, over time: `lanes`. on that date: `timeline`. only "are alike": `field`, the last
   resort, below level 2, with a rail for what the tiles share.
4. **Names, not sentences.** A part is a noun of 1 to 4 words beside its icon. The claim goes in `say`, which a talk reads aloud,
   and the state goes in the pill.
5. **Every part is connected, and every line says what travels on it.** A ribbon, call or trigger carries a bead ("release",
   "PR", "23 skills"); its weight says how much. A part with no link stands in the scene's rail ("tooling around it").
6. **Shape follows role.** One `hero` where the idea turns, `card`s for the main parts, `medallion`s for doors and services,
   `card-compact` for many small outputs. Two heavy parts of one scene never share an icon; use one icon family.
7. **A column is a quantity.** Its title is a count and a noun ("10 SOURCES"); a legend teaches the states once.
8. **3 to 12 parts a scene.** More means a group is missing: make the group a part that opens into its own scene.
9. **Every leaf is proved, read at its source.** Code from git at a pinned commit (`depth_code.py fill`), a quote verbatim with
   its link, a figure whose `src` says the command that produced it. A figure you remember is a guess.
10. **What is unresolved stays visible.** A part you cannot prove gets state `warn` or `bad` and its line says what is missing; the
    state rolls up, so it never looks settled from above.
11. **Ids are chosen once and locked** (a lock file the generator checks): a talk's `[[go: id]]` depends on them.
12. **Generate it, never hand-write it.** The document is rebuilt from the source, not maintained.

## How to make one, in order

1. **Model.** Read the source (a repo at a pinned commit, the docs, the tickets) and write a model: components, what each one is
   for, the relations with what travels on each, and where each fact was read. No layout yet. On a large topic, split the reading
   across agents and merge their models.
2. **Edit the scenes.** For each component with parts, choose the kind by its verb, the columns with their titles and counts, each
   part's slot, the hero, the rail, the links that tell the story (drop the ones that do not), and a caption of one sentence. This
   is the editorial layer: a small YAML beside the generator.
3. **Words and icons.** A name, a pill and one line per part (`texts`), an icon per part (`icons get <ref> --as data-uri`).
4. **Generate** the manifest from the model, the scene edits, the words and the icons; check the ids against the lock.
5. **Check, then look.**

```bash
uv run -q --with "webcompanion>=1.6.1" webcompanion-canvas check zoomable.json          # 0 errors: capacity, beads, columns, links
uv run -q --with "webcompanion>=1.6.1" webcompanion-canvas outline zoomable.json --tree   # read the names one level at a time
uv run -q --with "webcompanion>=1.6.1" webcompanion-canvas build zoomable.json --out ~/Outbox/<name>
uv run -q --script "$SKILL_DIR/../../tools/depth_check.py" ~/Outbox/<name>/index.html --from DEEP-A --to DEEP-B --text-hidden
```

From a glasshouse checkout, two more checks drive it the way a talk does: `uv run tools/depth_e2e_check.py --manifest zoomable.json
--ids ROOT-PART,DEEP-A,DEEP-B` (the talk compile, the stage and the page, each camera move must arrive), then a real call page with
`plugins/talk/tools/talk_render/render.py --repo plugins/talk --answer ANSWER --code FOLDER --out DIR` on an answer that shows the
board and goes to a deep part: every shot after a `go` must show that part, not the root.

Then open it yourself at 1440 x 900 and 390 x 844: the root, two scenes three levels down and one leaf. It is done when:

- with the words hidden (`--text-hidden`), every scene still shows its kind: columns and a merge, a centre and spokes, layers, a
  ring, lanes; a grid of blanks fails;
- the root beside the funnel that worked does not look like a wireframe;
- at no zoom are three levels of text on screen, and at no zoom is the canvas empty of pictures;
- no name, pill or line is clipped or under 9 px, and a scene shows at most 140 words outside its legend;
- a `[[go]]` to the deepest part lands on that part.

6. **Share** the folder with `@devdomains share` once; later builds go to the same `~/Outbox/<name>`, so the link stays.

A topic's model, generator, manifest and built page belong to that topic's project, in a folder that is never pushed when the
topic is private; only the engine lives here.

## In a talk

```
[[show depth: tasks/topic/zoomable.json | Topic]]       the manifest is a file under --code
[[go: store]]                                           the board named last, or the one holding the id
[[go: store, skills]]                                   the camera fits both
[[go: all]]                                             the root: the whole picture
[[go Topic: store]]                                     board named; the id list follows the LAST colon
[[point: node store]]                                   works too
```

Only a tag moves the camera; a sentence that names a part does not. A refused id is a problem line with the nearest ids. The camera
holds where the last `go` left it. When the viewer zooms by hand the stage stops following until "Back to the voice". A part's
`say` is what the talk reads as its summary.

## Format 1 (old documents only)

An outline of claims (`title`, `summary`, `tone`, `body` blocks) laid out as nested cards, contract sections 3.1 to 3.5, checked
by `tools/depth_doc_check.py`. Its grounding habits carry over to format 2's plates: read every source at its source, quotes
verbatim with an ellipsis for what is left out, code filled from git and verified with `tools/depth_code.py verify` before a build.
