---
name: deck
description: Use when the user wants to review or change a single-file HTML presentation deck — "open the deck", "let me comment on these slides", "show me the deck and let me steer it". Puts the deck on the canvas (one row per slide, one board per reveal step), takes the comments pinned on it, and edits the .html in place. When the deck does not exist yet — /deck with a new path, or with a topic instead of a path — it has the `slides` skill create it from the shared deck framework first, then opens it. Not for generic HTML editing. Triggered by /deck <path or topic>, and by a background task line `WEBCOMPANION_EVENT skill=deck`.
argument-hint: "<path to a deck .html, a folder containing one, or a topic for a new deck>"
allowed-tools:
  - Bash
  - Read
  - Edit
  - Grep
---

# /deck — comment on a deck on the canvas

The deck's `.html` is the document. The canvas (`/canvas`) shows it: one row per slide, headed by its
title, one board per reveal step (Start, Reveal 1, …), each captured from the deck in present mode. The
user pins comments on any step and presses Send; **you** edit the file. Nothing else writes it. The deck
had a page of its own until 1 December 2026; the canvas replaced it ("canvas can do everything").

`DC` below is `"$(claude-annotate root)/skills/slides/bin/deck-canvas"` (the slides skill's `bin/`).

The deck's `.html` is the document. The browser renders it; the user clicks any element and
comments; **you** edit the file. Nothing else writes it.

## Opening a deck

0. **A new presentation about a user interface is not a deck.** When the topic is what a
   screen, field, dialog or flow shows and how to use it, build it with the `spotlight` skill
   in this plugin instead and say so in one line; the rest of this skill is for decks that argue
   something. An existing deck is opened as below whatever it is about.

   **If there is no deck yet, create it first — never refuse.** People type `/deck` expecting a
   deck to appear, and a skill that answers "I only open existing decks" sends them away empty-
   handed. The deck is missing when the argument is a path that does not exist, or when it is a
   topic rather than a path (`/deck proposal for feedback tracking`).

   Creating is not this skill's job to do by hand: a deck must carry the shared framework
   (canvas, present mode, theme tokens), follow the decks folder's naming and house style, and
   pass a layout audit — all of which the **`slides` skill** in this plugin (Job 1) owns.
   Invoke it with the topic, or with the missing path's folder name as the slug, let it write and
   audit the deck, then come back here with the `.html` it created as the argument and carry on
   from step 1. Its house-style read counts as step 2's — say so rather than reading twice.

   If no `slides` skill is available in this session, say that in one line and stop. Do not
   hand-write a deck without the framework: it renders unstyled and cannot be exported.

1. Resolve the deck file from the argument, and set `DECK_PATH`/`DECK_NAME` — every later step in
   this skill uses both. A folder means the `.html` inside it with the same name as the folder.

```bash
ARG="<the argument exactly as given after /deck>"
if [ -d "$ARG" ]; then
  DECK_PATH="$(cd "$ARG" && pwd)/$(basename "$ARG").html"
else
  DECK_PATH="$(cd "$(dirname "$ARG")" && pwd)/$(basename "$ARG")"
fi
DECK_NAME="$(basename "$DECK_PATH" .html)"
echo "DECK_PATH=$DECK_PATH"; echo "DECK_NAME=$DECK_NAME"
```

   Shell variables do not survive between Bash tool calls. Every later block that uses
   `$DECK_PATH` or `$DECK_NAME` starts by setting them again from the two lines this one printed.

2. **Load the house style before anything else, and say out loud that you did.** A deck belongs
   to somebody who has already decided how their decks read — how long a slide may be, which
   words they refuse, what goes on a slide at all versus what they say over a live demo. Opening
   a deck without that is how you spend a session re-learning it one comment at a time.

   The decks folder is the deck's grandparent directory (`$DECKS/<deck-folder>/<deck>.html`).
   Read whichever of these exist, in this order — later files add to earlier ones, never replace
   them:

   ```bash
   DECKS="$(cd "$(dirname "$DECK_PATH")/.." && pwd)"
   for f in "$DECKS/PRESENTATION-STYLE.md" "$DECKS/README.md"; do
     [ -f "$f" ] && echo "=== $f ===" && cat "$f"
   done
   ls "$DECKS/playbooks" 2>/dev/null
   ```

   If `$DECKS/playbooks/` exists, it holds one folder per recurring meeting. Read the one whose
   slug matches this deck — a `2026.05.14-Board-Update` deck reads `playbooks/board-update/`. Read
   every file in it. The style file governs length, wording and density; the playbook governs
   structure and running order.

   If the deck's `theme:css snapshot of '<name>'` comment names a theme that has a
   `README.md` in `~/.config/slides/themes/<name>/`, read that too: it documents the
   components that theme adds.
   If that folder also has an `adapt.py`, run `python3 <folder>/adapt.py "$DECK_PATH"` after
   every edit you make, before you report the edit done: it moves the deck onto the theme's
   company template (margins, cover, footer), and the README's layout limits bind every slide —
   nothing may cross into the title band or the footer it describes.

   Then, in the same turn, tell the user in **two or three lines** what you loaded and the two or
   three constraints you will be holding to. Not a summary of the file — the specific limits that
   will bind the next edit, so they can correct you before you make one.

   If no style file exists, say so plainly in one line and carry on. Do not invent house rules,
   and do not go looking for them in other repositories.

3. **Put the deck on the canvas.** The webcompanion daemon must be up (`webcompanion status`; if it
   fails, tell the user to run `webcompanion doctor` and stop: never start it yourself).

   ```bash
   DC="$(claude-annotate root)/skills/slides/bin/deck-canvas"
   "$DC" "$DECK_PATH"
   ```

   It captures every slide (about two seconds a slide on a first run, only the changed slides after)
   and prints the canvas link, the same on every run, with the comments kept.

4. **Send wakes you by a fleet message**, as every webcompanion skill here (`skills/_shared/README.md`,
   "Waking a session by message"): its first line is `Fleet tell <n> from webcompanion: WEBCOMPANION_EVENT
   skill=deck sid=<sid> event_id=<id>`. The run prints `{"wake": …}` last; when it has a `note`, do what it
   says (`fleet join`). If the session still cannot be woken, run `"$DC" watch "$DECK_PATH"` with
   `run_in_background: true` instead: it prints the same line when Send is pressed, then ends.

5. Announce the link and end the turn.

## Handling a batch

1. `"$DC" comments "$DECK_PATH"` lists `batches` (sent) and `not_sent`. Each comment carries `slide`,
   `step` (1 is Start, 2 is after the first reveal), `text`, its `image` (look at it), and:
   - `element`: the element under the pin, with its source `lines` and `text`. Read those lines raw
     (`sed -n 'A,Bp'`) and edit that substring: the file holds `&mdash;` and `&nbsp;` beside their
     literal characters, so a grep for the shown text misses.
   - `slide_lines`: the whole slide's `<section>`, when no element is under the pin (an empty spot, an
     unclassed block). Read the whole range before editing.
   A comment on step `n` is about the slide as it stands then: "this appears too early" is about the reveal
   order (`data-frag`).
2. **Ground the words before you write them.** When a comment asks to reword a product concept, find what
   the project's own docs call it (a wiki or knowledge tool, then the repo's docs, then the ticket); keep the
   wording and say it is unconfirmed when nothing confirms it. Grounding only reads. A comment asking for
   options gets options in the reply, and the file waits.
3. **Hold the edit to the house style.** Shorter is the default direction; report the words before and
   after and the rule you applied; a slide that can only be fixed by shaving tight prose needs a picture
   instead (propose it, do not draw it; an icon is a ref from `icons find <words>`, embedded with
   `icons embed`). When the comment and the style file disagree, the comment wins
   for that edit; say which rule it departs from.
4. **Rules that are not negotiable:** change only the substring you mean, never reserialise the file;
   never touch the framework between `<!-- framework:css -->`/`<!-- /framework:css -->` or the
   `framework:js` markers (new CSS goes in a new `<style>` before `</head>`); never hand-edit the
   `/* pdf-export print rules */` block; never write `.pg` or renumber `.num`; do not regenerate the PDF.
5. Run the theme's `adapt.py` when step 2 found one, then `"$DC" "$DECK_PATH"`: it captures only the
   slides whose lines changed.
6. Answer each comment on its board: `"$DC" reply "$DECK_PATH" <comment id> "<what changed>"`, then
   `"$DC" ack "$DECK_PATH" <event id>`, then `fleet ack <n>` (or arm the watch again, step 4).

## What this skill does not do

- It does not create decks itself. A missing deck is created by the `slides` skill (step 0), then opened here.
- It does not edit in the browser; the user comments, you write.
- It does not publish anywhere.
