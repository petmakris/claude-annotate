# Maps, lane sequences, bars and graphs

Four diagrams, drawn the same way everywhere Claude draws: this repo's skills, the ai-building-blocks site, decks, pages and files. Claude writes a JSON spec; the library measures, lays out and draws the SVG; a small script plays it one step at a time.

| Diagram | Use it for | Spec has | Module |
|---|---|---|---|
| **map** | architecture: the parts of a system, where each caller comes in, where the rules live | `columns`, `boxes` | `skills/_shared/visuals/map_svg.py` |
| **bars** | how much, how long, how many: one bar a thing on a linear or log scale | `unit`, `bars` | `skills/_shared/visuals/bars_svg.py` |
| **graph** | a commit graph or a tree, and what a change does to it, before and after | `nodes`, `edges` | `skills/_shared/visuals/graph_svg.py` |
| **lane sequence** | a request over time: who calls whom, with what, and what each check decides | `actors`, `steps` | `skills/_shared/visuals/sequence_svg.py` |

The map and the lane sequence read three ways from one SVG (bars and graph are drawn in the same look for the stage and a talk call, and are not in `plugins/pages/tools/vz.py`): whole, for a page, a PNG or a slide; built up one step at a time; and followed one request step by step. The reveal is something the reader starts; at rest the diagram is complete.

## Commands

    uv run -q --script plugins/pages/tools/vz.py svg SPEC.json -o out.svg          # the drawing alone
    uv run -q --script plugins/pages/tools/vz.py html A.json B.json -o page.html   # one self-contained page with the player
    uv run -q --script plugins/pages/tools/vz.py html A.json --theme high-contrast -o page.html   # the theme: light (the default), dark, high-contrast, or system to follow the reader's dark mode
    uv run -q --script plugins/pages/tools/vz.py fragment SPEC.json                # the player, for a page that loads vz.css and vz-reveal.js
    uv run plugins/pages/tools/vz_check.py check out.svg                # Chromium: every fault, in every frame, light and dark PNGs
    uv run plugins/pages/tools/vz_check.py frames out.svg --out DIR --mode build|route   # one PNG per step, for slides

A drawing is done when `vz_check.py check` reports 0 faults and its light and dark PNGs look right.

`vz_check.py` checks the drawing alone. Open a page from `vz.py html` in a browser as well, because the page adds its own background.

## Rules for every diagram

- **The title is the claim**, a sentence with a verb, inside the drawing (`title`). It works alone on a slide.
- **Every word carries a fact**: a real name, a number, a consequence. A line that only restates the box name goes.
- **Real values only.** A made-up example is labelled "example".
- **Four colours, each with one meaning.** `blue` the AI or model path, `red` the central mechanism or the risky part, `green` where a rule holds or what passes, `amber` a warning, a cost or a workaround. No colour is ordinary.
- **`code` spans** in backticks become mono: names of functions, fields, routes.
- **Arrows point the way the call goes.** A dependency arrow points from the module that provides the code to the module that uses it, and the legend says so.

## Map spec

    {
      "title": "Three kinds of caller, one set of rules: every path ends in the same services",
      "subtitle": "optional",
      "columns": ["Who asks", "Entry point", "The tool layer", "The services"],
      "boxes": [
        {"id": "chat", "col": 0, "row": 1, "tone": "blue", "name": "A person in the app's chat",
         "lines": ["\"I paid the electricity bill\""], "b": 1, "r": 1},
        {"id": "ask", "col": 1, "row": 1, "tone": "blue", "name": "Ask Ledger", "b": 2, "r": 1,
         "lines": ["ctx: person, household, all scopes", {"text": "a card first for 31 tools", "tone": "blue", "r": 2}],
         "children": [{"id": "gemini", "tone": "blue", "name": "Gemini", "lines": ["picks `mark_paid` of 46 tools"], "r": 2}]},
        {"id": "services", "col": 3, "row": 1, "rows": 2, "tone": "green", "name": "Ledger services", "b": 4, "r": 4,
         "lines": ["the rules live here", {"text": "`bills.pay`", "gap": true}]}
      ],
      "zones": [{"label": "defined once, shared by both AI entry points", "tone": "red", "boxes": ["runtool", "tools"]}],
      "arrows": [
        {"from": "chat", "to": "ask", "tone": "blue", "b": 2},
        {"from": "rest", "to": "services", "label": "calls the services directly", "path": "hv", "b": 4},
        {"layer": "route", "from": "ask", "to": "runtool", "tone": "blue", "n": 3, "r": 3, "mono": true,
         "label": "runTool(mark_paid, args, ctx)"}
      ],
      "legend": [{"label": "calls"}, {"tone": "blue", "label": "an AI call"}, {"tone": "amber", "dash": true, "label": "a rule copied by hand"}],
      "captions": {"build": [{"title": "Who asks", "text": "…"}], "route": [{"title": "…", "text": "…"}]}
    }

- **Boxes** sit on a grid: `col`, `row`, and `cols` / `rows` to span. Boxes in a column share its width; a box is as tall as its lines unless it spans rows or says `"fill": true`. `children` stack inside a box under its lines. A line is text, or `{text, tone, mono, gap, b, r}`; `gap` adds space above it.
- **Zones** draw a dashed frame round boxes, with a label that wraps. A process or a service is a zone: its label is its name and port (`"talk server, port 8766"`) and its boxes are the parts it serves, so a named part is a box of its own and never only a column header.
- **Arrows** route themselves at right angles round other boxes. `path` forces a shape (`straight`, `hv`, `vh`, `hvh`); `offset` moves one sideways in px; `points` gives the corners outright. `"dash": true` draws the arrow dashed, and with `"tone": "red"` and the label `never` it is a relation that must not happen (a page that must not reach the database). Two arrows leaving or reaching the same point are spread apart. A label finds a spot beside its arrow clear of every box, label and line; when there is none, the gap widens.
- **Build** (`b` on any box, line, zone or arrow): the step at which the part appears when the map is built up. A child or a line takes its box's step unless it has its own.
- **Route** (`r`, and `"layer": "route"` arrows with a badge number `n`): the step at which a part joins the request's path. Route arrows show only while following the request; structure arrows (`layer` base) show only otherwise; parts the route never touches are dimmed.
- **Captions** for each mode, one `{title, text}` per step, show under the diagram while it plays.

## Bars spec

    {"title": "A miss costs a hundred times a hit", "unit": "ns", "scale": "log",
     "bars": [{"id": "l1", "label": "L1 cache", "value": 1, "note": "about four cycles"},
              {"id": "ram", "label": "Main memory", "value": 100, "tone": "red"}],
     "threshold": {"value": 10, "label": "loop budget"}}

`skills/_shared/visuals/bars_svg.py`: one row per thing, a bar as long as its value on one scale, a chip with the value and unit. `unit` is written once. `scale` is `linear` or `log`: a log board has ticks at powers of ten and a "log scale" badge, and refuses a value of zero or less. Non-numeric values, a bar with another unit, duplicate ids, series and markers are refused naming the bar. `note` is a second line under the label. One optional `threshold` is a dashed line. At most 24 bars. On the stage a bar is the key `bar:<id>`, and `[[point: bar X]]` and `[[point: rows A-B]]` light it.

## Graph spec

    {"title": "A rebase copies your commits onto the new tip",
     "nodes": [{"id": "a", "label": "base commit", "lane": "main"}, {"id": "c", "label": "new tip", "lane": "main"},
               {"id": "d", "label": "old work", "lane": "feature", "state": "ghost"},
               {"id": "d2", "label": "copied work", "lane": "after rebase", "state": "new"}],
     "edges": [{"from": "a", "to": "c"}, {"from": "a", "to": "d"}, {"from": "c", "to": "d2"}]}

`skills/_shared/visuals/graph_svg.py`: a commit graph or a tree only. A node is `{id, label, lane, state?, sub?}` and an edge runs from the older node to the newer. `state` is `same`, `new` (after only), `ghost` (there before, faint and dashed after) or `struck` (struck through after). With any state but `same` the drawing holds both frames, before above after (`<g data-frame="before">` and `after`), and `data-vb-before`, `data-vb-after` and `data-vb-both` give a viewBox for each, for a page that shows one at a time. Columns come from the layering of `flowchart_layout.assign_layers` (how many parents deep), rows from `lane`; leave `lane` out of every node and a tree gets a row per leaf. A duplicate id, an edge to a missing node and a cycle are refused naming the id. On the stage a node is `node:<id>`, an edge `edge:<a>-><b>#<n>`, and `[[point: before]]`, `[[point: after]]`, `[[point: both]]` and `[[point: node X]]` light them.

## Lane sequence spec

The sequence spec of `kind: "sequence"` (`plugins/pages/skills/annotate/references/block-kinds/sequence.md`), read as it is, plus:

- `role` on an actor: a second line in its head (`"one runner"`, `"the app's chat"`).
- `tone` takes the four colours above; the older tones still work (`edge` and `service` are blue, `internal` amber, `hot` red, `good` green).
- `label` and `sub` sit in a chip on the arrow; `sub` is mono. An `event` is a dashed reply with its words under it. A `self` step is one arc out of its lane and back, its chip beside the arc and its number left of the lane.
- `checks` on a step: `[{"label": "scopes", "ok": true}, {"label": "already paid", "ok": false}]`, drawn as ✓ / ✗ badges where the rule is applied.
- `n` on a step: its number in the walkthrough. Several arrows share a number; without any `n`, every arrow is numbered.
- `phases` become bands behind their rows.
- `outcome`: `{"tone", "title", "lines"}`, a box that closes the diagram.
- `captions`: one `{title, text}` per step number.

## In a page

Load `skills/_shared/static/vz.css` (the look, light and dark, every colour a `--vz-*` token) and `vz-reveal.js` (the player), and put each `vz.py fragment` where it goes. A page that sets its own colours overrides the `--vz-*` tokens on `.vz-player, svg.vz`.

## On the stage

During a talk call both diagrams step with the voice. A map is `[[show map | Title]]` with a map spec (or `stage.py show map:-`): it is drawn by `map_svg.render(..., keyed=True)`, which stamps a `data-key` on every part, and the voice builds it in its build order and then follows its route. A lane sequence is `[[show sequence | Title]]`: the stage draws it as its lanes (`plugins/talk/skills/stage/static/lanes.js`) in this same look, because the lanes also fit a phone, open a popup on each step and fold its boxes. `sequence_svg.render(..., keyed=True)` keys a sequence's steps and actors the same way, for any page that steps one.

The stage draws no Mermaid. `stage.py show diagram:-` turns a Mermaid graph or state diagram into a flowchart, drawn as a map, and a `sequenceDiagram` into a lane sequence (`scene.mermaid_spec`, `scene.mermaid_sequence_spec`); any other kind is refused with the JSON kinds to write instead.

## In a slide deck

`uv run -q --script plugins/pages/tools/vz.py deck SPEC.json --mode build|route -o part.svg` writes the drawing for a `/slides` deck: every part with a step becomes a `.frag`, so in present mode each click adds the next step, and the PDF and PNG exports show the whole. The slide's title states the claim, so the drawing leaves its own title out. `plugins/pages/skills/slides/references/components.md` says where it goes; `framework/inline.py` adds the look to the deck.

## Safety

The SVG is built from a validated spec. A spec holds words, never markup: every text is escaped, ids are prefixed with a checked uid, and captions travel as JSON text. Read `docs/security/diagram-rendering.md` before giving a spec any way to carry markup.
