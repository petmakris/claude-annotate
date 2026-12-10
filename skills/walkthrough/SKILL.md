---
name: walkthrough
description: Answer a codebase question as an ordered sequence of anchored steps walked in IntelliJ, not as terminal prose. Claude generates the steps, the IDE plugin walks the user through them, and the user can ask a question on any step which Claude answers in place. Triggered by /walkthrough <question>. Events arrive as messages from webcompanion: WEBCOMPANION_EVENT / WEBCOMPANION_FINISHED / WEBCOMPANION_CANCELLED.
allowed-tools:
  - Bash
  - Read
  - Write
  - Grep
  - Glob
---

# /walkthrough — guided code tours in IntelliJ

> Requires the companion IntelliJ plugin. Without it this skill has nowhere to
> render — install the `.zip` from the repository's Releases page first.

Turn a question about a codebase into a path through it: 5–12 ordered steps, each
anchored to a real `file:line`, walked step-by-step in IntelliJ. The user steps
forward and backward, and can ask a question on any step; you answer into that
step in place.

Use this instead of answering in terminal prose whenever the honest answer is
"here is the path through the code". No code is modified — this is a tool for
*understanding*, and in v1 you never edit files as part of a tour.

## Invocation

```
/walkthrough <question>
/walkthrough --diff <question>
/walkthrough --diff <ref>..HEAD <question>
```

- Plain form: a tour over existing code. Works for both "how does X work" and
  "how would I add X" — the difference shows up in where the last steps land.
- `--diff` form: a tour over a change that already exists (uncommitted working
  copy by default, or the given ref range). You narrate the change; you do not
  make it.

## On every invocation: the daemon must be running

walkthrough no longer ships a server. Storage, comment threads and the event
queue all belong to the **webcompanion daemon** — one always-on service per
machine, shared with every other skill and IDE plugin that talks to it. It is
installed and kept alive by launchd (macOS) or systemd (Linux), so there is
nothing to start per session and no port to negotiate.

Confirm it is up before doing anything else:

```bash
webcompanion status
```

If that fails, stop and tell the user — do **not** try to start it yourself
(a client that auto-starts a service races every other client doing the same):

```
webcompanion doctor      # both interpreters, config, zipapp, launchd job, health
```

If `webcompanion` is not on PATH at all, the daemon has never been installed
on this machine:

```
uv tool install webcompanion && webcompanion install-service
```

## Running the plugin's own code

`skills.walkthrough.push` and `skills.walkthrough.steps` both run out of the plugin's own tree, and `$CLAUDE_PLUGIN_ROOT` is
**not** exported into the Bash tool's shell. Reach them through
`claude-annotate`, the plugin's runner: Claude Code puts the plugin's `bin/` on
`PATH`, the runner finds the plugin root from its own location, and on a
machine with no python3 it prints a sentence naming the plugin and the fix
instead of a traceback. Each command below is self-contained — nothing has to
be resolved first or carried between Bash calls.

**There is no longer a step that creates an empty session before you
explore.** `push.py` mints the session and installs the steps document in the
same call, and it needs a real document to push — so the tour now appears
once you have explored the code and written the document, in "Validate and
push the document" below, not before.

## Generate the steps

**`Read` `references/generation-contract.md` before writing the document** —
its rules (5–12 steps, real anchors, execution order, the cross-step re-pass)
decide whether the tour is a defect.

Explore, then write the step list. For `--diff` tours, start from
`git diff` / `git diff <range>` and read the touched files around each hunk.

Write the document with the `Write` tool to your scratchpad as
`.steps.draft.json` — not into a session's state directory, since no session
exists yet:

```json
{
  "question": "<the user's question, verbatim>",
  "kind": "explain",
  "generated_ts": 0,
  "steps": [
    {"id": 1,
     "title": "Where sharing starts",
     "file": "src/main/java/com/acmeshop/api/OrderShareController.java",
     "line": 42,
     "snippet": "return shareService.share(id);",
     "role": "context",
     "markdown": "The REST entry point. Everything below hangs off this call."}
  ]
}
```

- `file` is **project-relative** (no leading `/`, no `..`).
- `snippet` is the **verbatim text of that line**, copied from the file you read.
  It is what re-anchors the step after the file shifts; a wrong snippet makes the
  step stale in the IDE.
- `role` is `context` (grey badge), `seam` (blue — where behaviour is extended),
  or `edit-site` (green — where new code goes).
- `id` values are positive integers, unique, in walking order.

## Validate and push the document

Never hand the document straight to `push.py` unvalidated — validation is
what keeps a malformed tour out of the IDE:

```bash
claude-annotate python - <<'PY'
import json, time
from pathlib import Path
from skills.walkthrough import steps as steps_module
p = Path("<scratchpad>/.steps.draft.json")
doc = json.loads(p.read_text())
doc["generated_ts"] = int(time.time())
errors = steps_module.validate(doc)
if errors:
    raise SystemExit("\n".join(errors))
p.write_text(json.dumps(doc, indent=2))
print(f"validated: {len(doc['steps'])} steps")
PY
```

A non-zero exit lists every problem at once. Fix the draft and re-run — do not
push an invalid document.

Then push it. This both mints the session and installs the document as the
`__steps__` item in one call:

```bash
claude-annotate walkthrough.push \
  --steps <scratchpad>/.steps.draft.json --cwd "$PWD"
```

Run this from the repository you are touring, so `$PWD` is the repo root. **Omit `--title`**: `push.py` takes the document's own `question`, so the free-form text never enters a shell argument. The output is JSON (`sid`, `slug`, `kind`, `url`, `title`); save `sid`. The push ends any other live walkthrough for this cwd. [`references/push-details.md`](references/push-details.md) says why.

## Tell the user where to walk

One sentence in terminal, then stop:

**"Walkthrough ready — <N> steps for `<question>`. Open the project in IntelliJ; step forward with the walkthrough shortcut and ask on any step."**

## How a question reaches you

Nothing to arm: no watcher, no `Monitor`. The daemon wakes this session with a
**message from webcompanion** each time a question is asked on a step in the IDE, and a message reaches an
idle session, however long it has been quiet. The design and every case are in
"Waking a session by message" in `docs/waking-a-session.md` of the webcompanion repository (github.com/petmakris/webcompanion), the package every skill here runs on.

Check the push's `wake` field once. When it has a `note`, do what it says: a
daemon too old means `webcompanion install-service`, then push again.

A question arrives as a message from webcompanion whose first line is
`WEBCOMPANION_EVENT skill=walkthrough sid=<sid> event_id=<id>`.
Handle the event as below and ack it with `webcompanion ack`; there is nothing
else to ack. An end the user makes in the IDE arrives the same way as
`WEBCOMPANION_FINISHED` or `WEBCOMPANION_CANCELLED`.

While this session is not running, the daemon keeps every question and the
panel says "Claude isn't listening — your question is saved". Nothing is sent
to it then. After a resume, run `webcompanion watch --kind walkthrough --sid <sid>` with
`run_in_background: true`: it prints each question still queued, oldest first.

Only `webcompanion end` ends a walkthrough: a quiet session is never ended
by the IDE.

## Handling an event

When a message from webcompanion names `WEBCOMPANION_EVENT`,
`WEBCOMPANION_FINISHED` or `WEBCOMPANION_CANCELLED`,
**`Read` `references/handling-events.md` and follow it** — it covers reading
the question, composing the answer, appending it to the step's thread, acking,
and the reply style.

## When the walkthrough is done

When the user reaches the last step with no more questions, or says they're
done with the tour, end the session:

```bash
webcompanion end --sid "<sid>"
```

Nothing arrives after it: an end Claude makes itself sends no message.

## Terminal cancellation

If the user says "scrap it" / "stop the walkthrough" while it is open,
run `webcompanion end --sid "<sid>" --cancel`. No message follows.

The user can also end it from IntelliJ: the panel's Dismiss button (⌥X)
clears the tour from the panel and the editor and cancels the session, so the
same `WEBCOMPANION_CANCELLED` arrives. A dismissed tour never comes back in the
IDE; a new `/walkthrough` shows as usual.

## Edge cases

Read [`references/edge-cases.md`](references/edge-cases.md) for each failure and what to do. Rules that always hold: never push an unvalidated document, never start the daemon yourself, never pass `--title "<question>"`, and answer each event in 2-4 sentences.
