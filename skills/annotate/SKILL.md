---
name: annotate
description: Render Claude responses as an interactive web page with span-based annotation. The skill never self-triggers, and plain prose never triggers it — the word "annotate" inside a sentence (e.g. "annotate that") is not an invocation. Trigger paths — (1) explicit command: the user types `/annotate` (or `/annotate resume [slug]`); the skill pushes the most recent prior assistant message through the pipeline, arms the session if there is nothing to push, or reattaches a past workspace; (2) live session: a prior `/annotate` in this conversation armed it — every substantive response (plans, analyses, multi-paragraph answers, lists of findings) routes through the browser until the user disarms; (3) watcher event: a task-notification arrives whose first stdout line starts with `WEBCOMPANION_EVENT`, `WEBCOMPANION_FINISHED`, or `WEBCOMPANION_CANCELLED` — that's a previously-pushed response's watcher reporting in, and the skill must be re-invoked to parse the payload and respond. In all cases the user reads in the browser, clicks any block to comment, and Claude updates that block in place when it responds.
allowed-tools: Bash, Read, Write, Monitor, mcp__claude_ai_Atlassian_Rovo__createConfluencePage, mcp__claude_ai_Atlassian_Rovo__updateConfluencePage, mcp__claude_ai_Atlassian_Rovo__getConfluenceSpaces, mcp__claude_ai_Atlassian_Rovo__getAccessibleAtlassianResources, mcp__plugin_atlassian_atlassian__executeRead, mcp__plugin_atlassian_atlassian__executeWrite
---

# /annotate — interactive annotation view

Long responses (multi-step plans, analyses, lists of findings) get pushed to a browser page where the user clicks any block to comment. Claude updates that block in place when it responds — no page reload, no re-push of the whole document.

This SKILL.md is the **router**: it tells you whether to act and which detailed reference to load. The heavy procedure lives in `references/`, loaded only when you need it — keep this file lean as block kinds grow.

## Phase map — read the matching reference, then follow it

Decide which situation you're in and **`Read` the named file before doing the work**:

| Situation | What it is | Read & follow |
|-----------|-----------|---------------|
| An annotate session is live (a prior `/annotate` this conversation) and you're composing a response that meets a routing trigger below | **Push** | `references/pushing.md` |
| The user typed `/annotate` — the explicit command is the only user trigger; the word "annotate" in prose is not | **Push** (postmortem/arm) | `references/pushing.md` |
| The user typed `/annotate resume` / `/annotate resume <slug>` | **Resume** a past workspace | `references/resuming.md` |
| The user typed `/annotate publish` (or `/annotate publish --refresh <page>`) | **Publish** the document to Confluence | `references/publishing.md` |
| A task-notification's first stdout line is `WEBCOMPANION_EVENT` / `WEBCOMPANION_FINISHED` / `WEBCOMPANION_CANCELLED` | **Handle event** — narrate what you're doing with `claude-annotate progress` as you go; the page shows it live and the reader has nothing else to go on | `references/handling-events.md` |
| The user says "scrap it" / "stop annotating" / "respond in terminal" while a watcher is armed | **Cancel** | `references/handling-events.md` (§ Terminal cancellation) |
| A block asserts something about specific code (a file, function, branch, line) | **Anchor it** | `references/code-anchors.md` |

The first six rows are independent lifecycles: pushing creates the page and arms a watcher; handling-events fires later, once per comment; resuming points an existing workspace at this conversation instead of creating one. The code-anchors row is not a seventh lifecycle — it's a per-block decision made inside whichever lifecycle you're already in, and `references/code-anchors.md` carries its own guard so it's also safe to read standalone (a rewrite reaches it with no push in the turn). Do not load a reference you don't need for the situation you're in.

## Routing decision (only while a session is live)

The skill never self-invokes: before the first `/annotate` of a conversation, answer in the terminal as normal, however long the response. Typing `/annotate` makes the session live. While it is live, route to the annotation view when ANY of the following is true about the response you are about to write:

- It is a multi-step plan with 2+ steps the user might want to comment on.
- It is an analysis with 2+ distinct claims or recommendations.
- It is a list of findings, options, or items (≥2).
- It contains multiple paragraphs each making a separable point.

DO NOT use the annotation view for:

- Single-fact answers ("the port is 5432").
- Yes/no responses.
- Short prose with no addressable claims.
- Status updates, summaries, brief acknowledgments.
- Tool-result discussions where you're just reporting what a command produced.

When in doubt, prefer the annotation view. Once you've decided to route, follow `references/pushing.md`.

While the session is live, the browser is the output channel: route every response that meets any trigger above, and the terminal carries only the URL announcement, one-line status notes, and answers genuinely too small to annotate — see `references/pushing.md` § The live-session rule.

## Verbosity mode — the default is a setting

Every push carries a verbosity mode: **`compact`** or **`detailed`**. The default is **`${user_config.annotate_mode}`**, the plugin's `annotate_mode` setting (`/config`); if it reads as a placeholder, it is `compact`.
Resolve the mode in this order, first match wins:

1. **Argument** — `/annotate detailed` or `/annotate compact` sets the mode
   explicitly (with or without content to push; combines with `resume`).
2. **The user's words this conversation** — "give me the full detail", "the
   long version" → `detailed`; "shorten this", "too much to read" → `compact`.
3. **Default** — `${user_config.annotate_mode}`.

The mode persists for the live session until the user switches it, and it decides
*how much of the composed response renders as blocks*, never *what you concluded*.
The composition contracts for both modes live in `references/pushing.md`
§ Verbosity mode — read that section as part of every push.

## Block-kind menu

Composing a push is a two-pass job: split the response into blocks, then run this menu over **every** block — assign the first kind whose trigger matches, and fall back to `kind: "markdown"` (markdown first; HTML only where markdown can't say it — see `references/pushing.md`) only for blocks no richer kind claims. Markdown is the fallback per block, not the default for the response. Before emitting a non-markdown kind, **`Read` that kind's reference for the exact spec shape**. **Tables are allowed, and each row is a comment target.** The page gives every body row of a markdown table its own id (`data-annotate-id`, from the row's first cell, slugged) and a small comment button, so the reader comments on a row without selecting words, and words selected inside a row arrive with that row's `step_id`. Use a table when the facts are a grid: several things each described by the same few attributes (options against criteria, files against what changes, steps against owner and status). Keep the first cell a short, unique name, since it makes the row's id. Use a list when the items are sentences, differ in shape, or one is long. A comment on a row, or on words in a cell, changes that row only: keep the table's shape and every other row, and keep the row's first cell as it was so its id stays (`references/handling-events.md`). The kinds:

| Kind | Use when | To emit, read |
|------|----------|---------------|
| `markdown` (default) | Prose, lists, tables, code, callouts. | `references/pushing.md` (How to push + Markdown first) |
| `explain` | **How a specific piece of code works** — the explanation rides on the code itself: spans marked in place, each label hanging off its own column, a bracket for a claim about a range of lines. Several notes on one line is the case it is for. The pane **walks** the notes one at a time in the order you write them, so `notes` is reading order, not file order; a note that is true in two places carries `spans` and marks both. Quote every span as a literal substring; never compute a column. Prefer this over `markdown` + a `code` anchor whenever the claims are *about named spans*, because that pairing makes the reader ping-pong between prose and pane. | `references/block-kinds/explain.md` |
| `compare` | **How code changes, before vs after**: two versions of a snippet side by side as a split diff (lines that stayed level, removed lines red on the left, added green on the right), painted like all page code. Use it instead of two fenced blocks; prose about the change goes in a markdown block beside it. | `references/block-kinds/compare.md` |
| `map` | **Architecture**: the parts of a system, where each caller comes in, where the rules live. Boxes on a grid of columns, arrows that route themselves, and a request's path the reader can follow step by step. | `references/block-kinds/map.md` |
| `sequence` | **A request over time**: ≥2 named entities interacting in temporal order, where who-talks-to-whom matters (code flows, request/response, event lifecycles). Drawn as lanes, the words on the arrows, with ✓/✗ checks where a rule is applied; the reader can step through it. | `references/block-kinds/sequence.md` |
| `flowchart` | **Branching logic**: decision/process-flow logic — guard clauses, validation pipelines, fan-in from multiple callers, success/error outcomes. Structured nodes/edges, role color, jump-to-source links. Give every `ref` an `href` — a ref is painted as a link whether or not it is one. Write `spec.source` (restricted Python, compiled) instead of nodes when the reader will want to change the flow — the source pane shows them which line draws which box, so they can name it. | `references/block-kinds/flowchart.md` |
| `flowchart` + views | The flowchart answers more than one reader's question and its edges cross. Measure with `views.check`, group the edges by question, verify. | `references/block-kinds/flowchart-views.md` |
| `decisions` | **One or more questions only the reader can settle** (use it for every new question): 2–4 options each with what it gives and costs, your suggestion with a one-line why, hard-to-undo ones first. Three buttons: go with it, see another way, write my own. A pick is a pending comment sent with Submit round; silence is never a yes, and mark one `answered` only from the reader's own pick or words. Title it with a claim and a count, in plain short words. | `references/block-kinds/decisions.md` |
| `jobs` | **The work, in order**: jobs with an id, a title, one line of what each does, what each waits on and a status (todo, running, done, blocked). Each job is its own comment target; a comment rewrites that job only. | `references/block-kinds/jobs.md` |
| `facts` | **Two to six key facts** as a strip of value and label under the title ("3 files", "2 days", "low risk"), wrapping on a phone and commented whole. | `references/block-kinds/facts.md` |
| `choice` | **Deprecated: new questions use `decisions`.** A decision point with 2–4 discrete options where the pick drives the next step. Options may carry `markdown` (code, lists) when the options are content; many similar questions share a `group` and render as a queue. | `references/block-kinds/choice.md` |
| `mockup` | A high-fidelity, interactive UI mock is clearer than prose or a static diagram — real `<style>`/`<script>`/Tailwind, hover, interaction. Renders in a sandboxed iframe. | `references/block-kinds/mockup.md` |

One diagram per concept; frame it with a short prose block — a diagram must add clarity, not decorate. Each reference also states when **not** to use that kind.

## Code anchors — for engineering answers

Independent of kind, **a block that asserts something about specific code
carries a `code` anchor to that code.** Prose naming a file, function,
branch or line with the code nowhere on screen is the failure this field
exists to fix. Before emitting anchors, **`Read` `references/code-anchors.md`**
for the field shape, the limits, and the check to run before announcing the URL.

## Session lifecycle

Storage, the page, comment threads and the event queue all belong to the
**webcompanion daemon** — one always-on service per machine, shared with every
other skill and IDE plugin that talks to it, and kept alive by launchd (macOS)
or systemd (Linux). annotate ships no server of its own: it renders its blocks,
pushes them as items, and registers its own front end as the session's
renderer. There is nothing to start per session, no port to negotiate, and the
daemon outlives every conversation using it.

Sessions persist **until explicitly deleted**, at
`~/.claude/webcompanion/workspaces/annotate/<sid>/`, addressed by `slug` in URLs
and in `/annotate resume`; a conversation ending doesn't delete one. Slugs are
unique **within a kind**, so pass `--kind annotate` wherever one is ambiguous.

Don't mint a fresh workspace on every push within one conversation. Each
push records its sid, slug, repo root and working `blocks.json` in this
conversation's marker (`~/.claude/annotate/pending-${CLAUDE_CODE_SESSION_ID}.json`,
printed by `claude-annotate session show`); every later push passes that slug, so it lands on the same page. See `references/pushing.md` for the push side
and `references/resuming.md` (step 4 of `/annotate resume <slug>`) for resume. To reopen a workspace from a past
conversation, the user can open the daemon's list page (the `index` that
`claude-annotate session lookup` prints; it lists every live workspace,
filterable by project), or you can run `/annotate resume <slug>` — see
`references/resuming.md`.

## Maintainer notes

`docs/` is the maintainer's shelf, never loaded at runtime: `token-budget.md` (cost characteristics), `gallery.html` (every block kind on one page against the real stylesheets — open it after a visual change), `free-html-direction.md` (open discussion on replacing typed kinds with free-form HTML), `richer-block-kinds-plan-archived.md` (the superseded plan, kept as history), `no-sections-design.md` (the decision record for the page without sections), `no-sections-plan.md` (the plan that built it).
