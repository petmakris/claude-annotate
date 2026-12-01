---
name: deck
description: Use when the user wants to review or change a single-file HTML presentation deck in a browser — "open the deck", "let me comment on these slides", "show me the deck and let me steer it". Renders every slide, lets any element be commented on, and edits the .html in place. When the deck does not exist yet — /deck with a new path, or with a topic instead of a path — it has the `slides` skill create it from the shared deck framework first, then opens it. Not for generic HTML editing. Triggered by /deck <path or topic>. Events arrive as fleet messages from webcompanion: WEBCOMPANION_EVENT / WEBCOMPANION_FINISHED / WEBCOMPANION_CANCELLED.
argument-hint: "<path to a deck .html, a folder containing one, or a topic for a new deck>"
allowed-tools:
  - Bash
  - Read
  - Edit
  - Grep
---

# /deck — comment on a rendered deck

**Review a deck on the canvas first** (1 December 2026): `../slides/bin/deck-canvas DECK.html` lays it out
as one row per slide and one board per reveal step, with comments; the slides skill's "The deck on the
canvas" has the commands. Its session is the deck's own (kind `deck`), so it takes over this skill's page.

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

3. **The daemon must be running.** deck no longer ships its own server — storage, the event
   queue and the page itself all belong to the **webcompanion daemon**, one always-on service
   per machine, shared with every other skill and IDE plugin that talks to it. Confirm it is up
   before doing anything else:

```bash
webcompanion status
```

   If that fails, stop and tell the user — do **not** try to start it yourself (a client that
   auto-starts a service races every other client doing the same):

```
webcompanion doctor      # both interpreters, config, zipapp, launchd job, health
```

   If `webcompanion` is not on PATH at all, the daemon has never been installed on this machine:

```
pipx install webcompanion && webcompanion install-service
```

   `skills.deck.push` runs out of the plugin's own tree, and `$CLAUDE_PLUGIN_ROOT` is **not**
   exported into the Bash tool's shell. Reach it through `claude-annotate`, the plugin's runner:
   Claude Code puts the plugin's `bin/` on `PATH`, the runner finds the plugin root from its own
   location, and on a machine with no python3 it prints a sentence naming the plugin and the fix
   instead of a traceback.

   Then push the deck and keep it pushed. `--watch` does the first push, prints its JSON, and
   then stays running, re-pushing every time the file changes on disk — whoever changed it, you
   with the Edit tool, a script, or the user in their editor — until the session ends. Run it
   with the Bash tool's `run_in_background: true`:

```bash
claude-annotate deck.push \
  --deck "$DECK_PATH" --cwd "$PWD" --title "$DECK_NAME" --watch
```

   Read the JSON from the background task's output: `sid`, `slug`, `kind`, `url`, `wake`. Save
   `sid` — you need it to ack. When `wake` has a `note`, do what it says (see "How a comment
   reaches you" below).

   **One deck, one URL.** A push without `--slug` attaches to the live session already showing
   this deck file, so running it again (a new conversation, a restarted watcher) keeps the URL
   the user has open. Never pass the id out of the URL as a way to "stay on the same session" —
   there is no need, and before this was fixed it created a new session on every push.

4. Announce the `url`.
5. End the turn. There is no watcher to arm: see "How a comment reaches you".

## How a comment reaches you

Nothing to arm: no watcher, no `Monitor`. The daemon wakes this session with a
**fleet message** each time a comment is asked on the deck's page, and a message reaches an
idle session, however long it has been quiet. The design and every case are in
"Waking a session by message" in `skills/_shared/README.md` under the plugin root (`claude-annotate root`).

Check the push's `wake` field once. When it has a `note`, do what it says: not in
the fleet means `fleet join` (no new push needed); a daemon too old means
`webcompanion install-service`, then push again.

A question arrives as a fleet message whose first line is
`Fleet tell <n> from webcompanion: WEBCOMPANION_EVENT skill=deck sid=<sid> event_id=<id>`.
Handle the event as below, ack it with `webcompanion ack`, **then
`fleet ack <n>`**. An end the user makes in the IDE arrives the same way as
`WEBCOMPANION_FINISHED` or `WEBCOMPANION_CANCELLED`.

While this session is not running, the daemon keeps every question and the
panel says "Claude isn't listening — your question is saved". After a resume,
run `fleet join` if the session did not rejoin by itself, and handle every
message not yet acked.

## Handling a comment

When a fleet message from webcompanion names
`WEBCOMPANION_EVENT skill=deck sid=<sid> event_id=<id>`, **`Read`
`references/handling-comments.md` and follow it** before touching the file. It
covers the envelope's three scopes, reading the line range raw, grounding a
product term before rewording it, the house-style rules every edit is held to
(and the ones that are not negotiable: never reserialise the file, never touch
the shared harness), re-pushing, reporting the change and acking.

## One caution about sharing

Reads under `/s/<slug>/` are ungated by design — that is what makes a workspace
link shareable. For a deck that means anyone who can reach the daemon's port and knows the
slug can read the whole file. On loopback that is only you. If the daemon has been
bound beyond loopback, do not open a deck you would not hand over.

## What this skill does not do

- It does not create decks itself. A missing deck is created by the `slides` skill (step 0), then opened here.
- It does not edit in the browser; the user comments, you write.
- It does not publish anywhere.
- It does not fix what its badges report on its own; the user comments, you fix.

## What the page offers the user

- Two views, switched by the two icons in the header: **Scroll** (every slide in one column,
  each with its label row, as wide as the column while the whole slide still fits the window's
  height; a slide with `.frag` reveal steps shares its row with one smaller frame per step,
  "step 1" … "step n", each showing the slide after that step, wrapping under it, and an
  element clicked there is commented on with its `step`) and **Slide** (one slide at a time, filling everything between a 32px
  header and a 38px bottom strip; the strip carries ‹ numbered slide chips whose dots mirror each
  slide's check badges ›, and the current slide's badges, reveal steps, comment and ▶). ← → move;
  the URL's `#slide-N` keeps the place.
- A header with **Deck** (comment on the whole deck) and **Present** (the real deck, scripts
  running, in a sandboxed tab).
- On every slide label: the check badges, a **reveal** scrubber when the slide has `.frag`
  steps (0 … n, or all — purple numbers on the slide show each element's step), a **comment**
  button for the whole slide, and **▶** to present from that slide (decks on framework 2.1+).
