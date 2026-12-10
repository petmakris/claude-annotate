# Depth mode: how to write a document that is read by zooming

The reader starts on one sentence that is true of the whole topic. Every step in shows the claims that sentence rests on, and the
last step shows one claim with its proof. This file is the author's guide; the exact data format is
[depth-contract.md](depth-contract.md), and `tests/fixtures/depth-mini.json` is a small valid document (an invented house tour).

## The nine rules

1. **Each layer is a complete, true summary.** Read the root, then its children, then theirs: at each layer the reader has the
   whole topic at that altitude, never a table of contents.
2. **Children refine and never contradict.** A child may add detail, a number or a qualification; it never reverses its parent.
3. **Altitude is chosen by the question the layer answers.** L0: what is the answer? L1: what happened, or what are the parts?
   L2: which finding or claim? L3: where exactly (a file, a ticket, a message)? L4: the proof. Do not mix altitudes in one layer.
4. **Fan-out is 0 or 2 to 7.** One child is an error: merge it into its parent. More than seven: group them under a new claim.
5. **What is unresolved stays visible.** A leaf you cannot prove is tone `open` and its summary says what is missing. A container
   shows the worst tone below it and how many leaves are open, so an open item can never look settled from above.
6. **Every leaf is proved.** Code (from `depth_code.py fill`), a quote with its https link, a chips block with an https link, or a
   figure, table or status whose `src` says where it was read.
7. **A title states one claim.** A sentence, at most 100 characters, that is true on its own. A summary (at most 200) says the
   node's whole content at its altitude and is never equal to its title or to a sibling's summary.
8. **A real example first.** Put the concrete case (the file, the line, the quote) in the leaf; the rule that it illustrates goes in
   its parent.
9. **No coordinates.** No `x`, `y`, `w`, `h`, `levels` or `scale`: the page lays the outline out. Colour comes from `tone`, never
   from the file.

## Writing it, in order

1. **Gather.** List every source and read each at its source: `git show REF:path`, the ticket's change history, the message itself.
   A figure you remember is a guess; re-run the command and put the command in `src`.
2. **Leaves.** One claim, one proof. Quotes are verbatim (an ellipsis `...` marks what you left out) and carry `who`, `date` and
   the link. Code is a `code` block with `from`, filled by `tools/depth_code.py fill` and never typed.
3. **Group upward.** Put leaves that support one claim under that claim; write the claim from what its children say.
4. **Root.** Stop when one sentence is true of the whole. Say only what the sources support; do not name a cause they do not state.
5. **Ids.** Short kebab-case slugs (`^[a-z0-9][a-z0-9-]{0,63}$`), unique, never renamed, never `all`.
6. **Check.** `canvas.py check`, `canvas.py outline MANIFEST --tree` (read one layer at a time), `depth_doc_check.py`.
7. **Look.** Build it, open it, zoom through every layer at a wide and a narrow window.

## A node, a block

```json
{ "id": "oven-door", "title": "The oven door seals", "summary": "A strip of paper stayed in the closed door.",
  "tone": "ok",
  "body": [{ "kind": "code", "title": "src/Door.java", "lang": "java",
             "from": { "repo": "~/projects/house", "ref": "3f9c2d1", "path": "src/Door.java", "start": 1, "end": 10, "hl": [5] } }] }
```

Block kinds: `text`, `bullets`, `code`, `chips`, `status`, `table` (a cell `{"t": "...", "to": "node-id"}` flies to that node),
`figure`, `quote`, `svg`. Tones (on leaves only): `real`, `withdrawn`, `ok`, `ready`, `open`, `neutral`. `refs` lists node ids a node
depends on. A container may carry one overview block.

## Code from git

`tools/depth_code.py fill MANIFEST` reads `git -C repo show ref:path`, cuts `start..end`, paints it with Shiki (GitHub Dark Default,
`tools/shiki`; run `npm ci` there once), marks the `hl` lines (file line numbers, `5` or `"12-13"`), sets `start` and, when `href`
is unset, derives the remote's `/blob/<ref>/<path>#L<start>-L<end>` link. It fails when the file or range is not at that ref.
`tools/depth_code.py verify MANIFEST` re-reads every `from` and checks the baked text equals the file; run it before every build.
Use a full commit hash in `ref` for a stable link. A real line is often wider than 70 characters: `fill` reports how many.

## Grounding a finished document

`tools/depth_doc_check.py DOC --quotes SOURCE.txt` checks that every quote appears verbatim in its source (line wraps and runs of
spaces are ignored), that every leaf is proved, ids are unique, fan-out is 2 to 7, tones sit on leaves, `refs` and `to` name nodes,
the node layers are within 4 to 6, the root's roll-up names its open count, and `depth_code.py verify` passes.

## In a talk

```
[[show depth: tasks/topic/depth.json | Topic in layers]]      the manifest is a file under --code
[[go: oven]]                                  the board named last, or the one holding the id
[[go: oven-door, oven-fan]]                           the camera fits both
[[go: all]]                                                     the root: the whole document
[[go Topic in layers: garden]]                           board named; the id list follows the LAST colon
[[point: node oven]]                          works too
```

Only a tag moves the camera; a sentence that names a node does not. A refused id is a problem line with the nearest ids. The camera
holds where the last `go` left it. When the viewer zooms by hand the stage stops following until "Back to the voice".
