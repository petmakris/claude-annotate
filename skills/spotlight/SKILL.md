---
name: spotlight
description: Explain anything longer than a paragraph as one self-contained HTML page, one part at a time. The real screen fills the page; each part is ringed and a small balloon beside it says what it is; a part with no screen is a card. A balloon or card can ask Yes/No, one choice, several choices or a note, and every answer collects in one block to paste back to Claude. The first choice for a report, a walkthrough, a proposal, a decision, a help page or any explanation of what a screen shows; /slides and /deck send UI explanations here. Triggered by /spotlight <topic or spec>, or by any request to present, walk through, report or explain.
argument-hint: "<topic, or the path to a spotlight.json>"
allowed-tools:
  - Bash
  - Read
  - Write
  - Edit
---

# /spotlight — a screen, explained one part at a time

**Reach for this first whenever Claude explains something longer than a paragraph, and always when the
subject is a user interface.** "Make a presentation about what changed in Jira", "walk the team through the
new field", "report what the run changed", "propose the design and ask me to decide": each of those is a
spotlight. The reader sees the real screen, each part is ringed, and a balloon beside it says what it is and
what to do with it; a question sits on the part it is about. A deck (`/slides`) is only for a talk given to a
room; never squeeze screenshots into 1280×720 slides with numbered badges and a legend.

## What a reader gets

- **The screen fills the page.** One screen at a time, as large as the page allows: a **screenshot**
  (boxes in its own pixels), **live HTML** (a copy of the real element, parts found by CSS selector), or a
  **card** (no screen: text, facts, a table, questions).
- **A balloon per part.** Each part is ringed in dashed amber, and a small dark balloon with its number,
  a title and a line says what it is. A balloon sits in the empty space around the screen when there is
  room, joined to its ring by a dashed line, and on the screen, with a pointer, only when there is none.
- **The top bar** carries the part's title and one short line. A longer text goes into a panel in a column
  right of the screen.
- **Questions.** A balloon or a card can ask: Yes / No, one choice, several choices, and a note. Every answer
  collects under **Answers** (top right) and on a last page, as one block to copy back into the chat:
  ```
  Answers · Skill settings · Your skills get settings (2026.12.07-skill-settings-proposal)
  GO · Start the plan: yes
  P29 · Polish 29, Unpark runs without confirmation: yes · note: "a confirm like Park has"
  Not answered: P1, P2
  ```
  Answers survive a reload. A dot per part sits in the bottom bar: orange outline while its question waits,
  filled once answered.
- Previous / Next, the dots, `←` `→` `Home` `End`, and `#part-N` deep links.
- Under 700 px the screen sits on top with numbered pins, and the balloons are listed under it.
- On the backdrop (`bd bd-${user_config.backdrop}`), the same in dark mode. The look is the plugin's `backdrop` setting (`/config`), which `build.py` reads as `CLAUDE_ANNOTATE_BACKDROP`; if the look above reads as a placeholder, it is mist. Inter and JetBrains Mono.

**Use it whenever Claude explains anything longer than a paragraph** (Petros, 7 December 2026: "I want to
make the spotlight the way claude code communicates with me in every complex case"): a report, a change, a
proposal, a decision. Put the questions on the parts they are about, so he answers while looking at them.

## Files

| File | Role |
|---|---|
| `template.html` | The viewer. Every spotlight uses it unchanged; a look that should change for every future spotlight changes here. |
| `build.py` | `python3 build.py <folder>/spotlight.json` writes the page with every image embedded. A spec with `crop` needs Pillow: `uv run --with pillow python build.py …`. It refuses a box or a note that leaves its image, a step or a note without a title, a box on an HTML screen, a focus on an image screen, two questions with one id and a question with fewer than two options. |
| `check.py` | `uv run --with playwright python check.py <page>.html <review-dir>` walks every part at 1440×900 and 390×844, in dark mode: sideways scroll, a part that rings nothing, a ring outside its screen, a balloon off the stage, two balloons on top of each other, a balloon covering a ring, a missing pin on the phone, a card taller than the stage, a dark page background. It writes `desktop-NN.png` and `phone-NN.png`, one per part: look at them, and use them where the HTML cannot go (a Confluence page). |

Run both from `$(claude-annotate root)/skills/spotlight/`.

## The spec: `spotlight.json`

```json
{
  "tag": "Team · Tool",
  "title": "What the reader is about to understand, as a sentence",
  "link": "https://… (optional: the title links here)",
  "out": "my-spotlight.html",
  "footer": "Where the screens come from, shown under each screen",
  "css": "stage.css (optional: styles for HTML screens)",
  "theme": "acme (optional: a slides theme whose spotlight.css restyles the page; none named, the viewer keeps its own look)",
  "screens": [
    {
      "id": "create",
      "label": "Create",
      "phase": "today",
      "image": "assets/create.png",
      "crop": [300, 0, 840, 900],
      "source": "Create dialog",
      "steps": [
        {"title": "A claim, with a verb", "text": ["One or two short sentences."],
         "facts": [{"big": "5", "small": "spaces"}]},
        {"box": [999, 8, 91, 32], "title": "Press Create", "text": "The usual button."},
        {"title": "Three small things on this dialog", "text": "Press Yes on each one to fix.",
         "notes": [
           {"box": [58, 240, 292, 145], "n": "21", "title": "Disk figures may be weeks old",
            "text": "Not refreshed with the page.",
            "ask": {"id": "P21", "label": "Polish 21, disk figures", "kind": "yesno"}},
           {"box": [718, 102, 136, 39], "also": [[515, 9, 219, 31]], "n": "29", "title": "Unpark runs at once"}]},
        {"boxes": [[58, 240, 292, 145], [58, 400, 292, 172]], "title": "Two parts at once"}
      ]
    },
    {
      "id": "decide",
      "label": "Decision",
      "card": true,
      "steps": [
        {"title": "Start the plan?", "body": ["One or two sentences, or an HTML table."],
         "facts": [{"big": "142", "small": "values found"}],
         "asks": [{"id": "GO", "label": "Start the plan", "kind": "choice", "q": "Start it now?",
                   "options": ["Yes", "Change something first", "No"]}]}
      ]
    },
    {
      "id": "panel",
      "label": "The panel",
      "html_file": "assets/panel.html",
      "steps": [
        {"focus": "[data-row=sandbox]", "title": "…", "text": "…",
         "examples": [{"draw": "<code>dev</code>", "means": "What this state means.", "seen": "TICKET-1 · 11 Nov"}]}
      ]
    }
  ]
}
```

- A screen has `image` (PNG or JPEG, relative to the spec) or `html` / `html_file` (a fragment:
  a copy of the real element, with whatever attributes make its parts easy to select).
- `box` / `boxes` are `[x, y, width, height]` in the **full** image's pixels, also when the screen
  has a `crop`. Measure them on the image; never guess. `focus` is one selector or a list.
- `crop` cuts the part of a screenshot that matters, so it is drawn larger. A full 1440×900
  capture shrunk into the left column is too small to read: crop every screenshot to the
  region its steps talk about, with enough around it to place it.
- `notes` are the balloons: each has `box` (image screen) or `focus` (html screen), a `title`, optional
  `text`, `n` (the number shown; default its place), `also` (more boxes ringed with it) and `ask`. A
  step's own `boxes` / `focus` are ringed without a balloon, so its title and line carry them: older specs
  build as they are.
- `asks` on a step, and `ask` on a note, are questions: `id` (unique in the spec; it starts each answer
  line), `label` (what the answer line calls it), `kind` (`yesno`, the default, `choice` or `multi`),
  `options` (`yesno` gets Yes and No) and an optional `q` printed above the buttons. Every question can
  take a note.
- A screen with `"card": true` has no screen: its steps show `body` (paragraphs, HTML allowed), `facts`
  and `asks` in a centred card.
- The spec's `id` names the answer block and the answers kept in the browser; it defaults to the title.
- A step with no box, focus or note shows the whole screen: use it for the opening part.
- A screen's optional `title` is the claim the whole screen makes; it shows in bold above every
  part's heading on that screen.
- `phase` (`today` green, `design` amber, optional) marks a screen as the app as it is or as a
  proposed design; a design screen's chip says Design.
- `title`, `text`, `facts`, `examples` and `source` take inline HTML (`<code>`, `<em>`, `<b>`, a
  link). The spec's author is Claude; nothing from a reader goes in unescaped.
- An icon in an `html` screen or a part's text comes from the shared icon library: write
  `<img src="icon:<ref>?size=48">` (a ref from `icons find <words>`) and run `icons embed` on the built
  page after every build.
- A spec in the older feature-walkthrough shape (`ticket`, `ticket_url`, `summary`) builds as is:
  `ticket` becomes the tag, `ticket_url` the link, and the page is named after the ticket.

## Steps

1. **Decide the screens and the parts.** One screen per place the reader looks; two to four
   parts per screen, each about one thing on it, in the order the reader would use them. The
   first part of the first screen is the opening: what this is, with facts when there are
   numbers worth keeping.
2. **Capture.** Real screens with real data, never a mock-up passed off as the app. A screen the
   user's accounts are needed for is captured in their browser, in a tab you open and close;
   never sign in for them. Save at 1440×900, viewport only.
3. **Measure the boxes** on the image (in pixels: crop the image in your head, or open it), and
   pick each screen's `crop`.
4. **Build, then check, then look** at every `desktop-NN.png`: each ring on what its part
   names, each balloon beside it or joined by its line, nothing important covered, the text legible. Fix and rebuild until the check
   reports 0 faults and the PNGs look right.
5. **Share it** the way the user's instructions say (a share link, a replaced file at its old
   link). The `.html` is the master; it renders offline except for the web fonts, which fall
   back to the system's.

## On the stage and in a call

The same spec is also a stage board, drawn with the stage's own spotlight (`spotlight.js` in the webcompanion package, the
older look: dimmed screen, text beside it). It draws a step's own boxes and focus, but not notes, card screens or questions yet:

- `uv run -q --script "$(claude-annotate root)/skills/stage/stage.py" show <name> screen:<path/spotlight.json>` puts it on the
  stage, Back and Next stepping through the parts; the images stay in the spec's folder.
- In a /talk call, `[[show screen: <path/spotlight.json> | Title]]` brings it in. The voice steps it: a part comes in
  with the sentence that says its title, and `[[point: part 3]]` or `[[point: part "title"]]` lights one. So write
  titles you will say aloud. The sentence being said stays at the foot of the stage; the panel keeps the part's text.
- The parts are numbered p1, p2, ... in the spec's order, across every screen.

## Writing

The house style of whoever the spotlight is for applies (a `house-style` skill, a decks folder's
`PRESENTATION-STYLE.md`): load it first. Beyond it:

- A part's title is the claim it makes, a sentence with a verb, and fits in two lines.
- Text is two or three short sentences. What does not fit is a second part, never a smaller font.
- Say what the reader does with the part ("Tick each box when…"), not how it was built.
- Every fact on a part is checked at its source in the same session; a claim about what someone
  said quotes them.
