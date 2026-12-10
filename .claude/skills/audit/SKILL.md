---
name: audit
description: Master codebase audit for claude-annotate. Runs all focused sub-audits — `/audit-engine-boundary`, `/audit-http-surface`, `/audit-plugin-manifest`, `/audit-docs-truth`, `/audit-code-health`, `/audit-demo`, `/audit-tests`, `/audit-failing-tests` — then presents one unified actionable report. Use when the user says "/audit", "audit the codebase", "run a full audit", "full sweep", or wants everything checked instead of one targeted sub-audit.
user-invocable: true
---

# /audit — master orchestrator

The user runs this for the **full sweep**. This skill owns no checks itself. It dispatches the focused sub-audits and stitches their reports into one delivery. Each sub-audit is independently invocable — when the user already knows where the drift lives, run that sub-audit directly instead. This master exists for the "check everything" case.

## The audit contract (binding on every sub-audit)

An audit is only useful if its output is **actionable without hand-waving**. Every item any sub-audit returns must be **exactly one of two kinds**:

- **Violation** — objectively wrong against a written rule. A Violation must hold **100% of the time**: if a knowledgeable reader could reasonably say "that's fine because…", it is **not** a Violation and must not be reported as one. **A false positive is a bug in the sub-audit, not a nuance to explain at delivery.** When a reported item turns out to be fine, the fix is to **harden that sub-audit's SKILL.md** (add the case to its allowlist / tighten its check) so it never fires again — not to footnote it.
- **Decision** — a genuine either/or that needs the user's judgment. Still actionable — the user acts by deciding — but it lives in the **Optional / Decision** bucket, clearly labeled as a question, never mixed into the Violation buckets.

Two corollaries the sub-audits must honor:

1. **Check against a source of truth, not a regex hunch.**
2. **Build the file universe from `git ls-files`** so nothing is structurally invisible.

When delivering, if you feel the urge to write "this was flagged but it's actually fine," stop: that item should have been filtered by the sub-audit. Note it for a sub-audit fix instead of shipping it as a finding.

## Sub-audits

| Sub-audit | Owns |
|---|---|
| `/audit-engine-boundary` | The shared layer: `webcompanion_client.py` as the one daemon client, reached by import rather than reimplemented; the two-importer rule for `skills/_shared/`; static copies matching their canonical source; nothing in the repository starting a server. |
| `/audit-http-surface` | The route contract between the webcompanion daemon and this repository's clients (IntelliJ, VS Code, Python), the `FakeReviewServer` test double, the contract version every client sends, and the daemon's `_require_owner()` write gate. |
| `/audit-plugin-manifest` | `.claude-plugin/marketplace.json` as the registry of what ships; each skill reaching its installed code through the `bin/claude-annotate` runner; root-shared surfaces (`bin/`, and `hooks/`/`commands/`/`agents/` if they reappear). |
| `/audit-docs-truth` | Whether the prose is true — progressive-disclosure structure across all nine skills, and README and skill-doc claims against the tree. |
| `/audit-demo` | The talk stage demo (`plugins/talk/skills/talk/demo.md`): every board and way to steer one shown, its narration true to the code it shows, and board features added since it last changed. |
| `/audit-tests` | Whether the tests keep up with the code: small bugs planted in the lines changed since the last audit, each one no test fails on reported as an unguarded change; flaky tests; and tests that run exactly the same lines as another, as candidates to merge. Runs the suite many times, so it takes minutes; run it alone. |
| `/audit-failing-tests` | Whether the whole suite passes on a fresh machine: a clean worktree of origin/main, an empty HOME, Python 3.9 and the newest Python. Under `/audit` it only reports the failures; typed on its own it also fixes them. |
| `/audit-code-health` | Generic health across Python, Java and the VS Code extension — dead code, duplication, swallowed exceptions, missing timeouts, risky code with no test beside it. |

`test_umbrella_dispatch_table_matches_disk` only checks this table against
disk, not the frontmatter `description` above — a sub-audit named here but
missing from the description would pass the test and still mislead whoever
reads `description` to decide whether to invoke `/audit`. Keep the two in
sync by convention when adding a sub-audit: add it to both the description
and this table together, even though only the table is enforced.

## Workflow

1. **Dispatch.** Run each sub-audit. If the user has approved subagent use, launch one Explore agent per sub-audit in parallel with this prompt:
   > "Follow the instructions in `.claude/skills/<sub-audit>/SKILL.md` exactly and produce that skill's report. Do not deviate from the format defined there. When done, return your full report verbatim — no preamble, no summary, no commentary."

   If subagents are not available or not approved, run the sub-audits inline, in sequence, following each SKILL.md exactly. **Never skip a sub-audit** to save time — say so explicitly if one could not be run.

2. **Wait.** Collect every sub-audit's report before formatting anything.

3. **Compose the master report.** Merge all items into one cross-audit actionable list: a top verdict line, then the priority buckets with every sub-audit's items pooled, each labeled `{audit} N` so it stays addressable.

## Output template

```
Audit — claude-annotate — actionable items

Scope: full sweep across {N} sub-audits. Scanned {M} tracked files.
Verdict: {one sentence — strongest finding across all sub-reports, or "nothing actionable across the board".}

**Critical — fix first**
1. **{audit} {n}** — {what is wrong, compressed}. {imperative fix}.

**Medium — correctness & maintainability**
...

**Low — hygiene & docs**
...

**Optional — improvements, not drift (only if you want them)**
...

Nothing actionable from: {audits that came back clean}.

Want detail on any item? Say "explain {sub-audit} N" (e.g. "explain http-surface 2") and I'll show the file:line and the fix as concrete steps.
```

`{M}` is the repository-wide tracked-file count, `git ls-files | wc -l`. No
sub-audit reports a uniform file count of its own — engine-boundary counts
shared modules and assets, http-surface counts routes, docs-truth counts
claims, code-health counts Python, Java and extension files separately — so this is not a sum of theirs;
count the tree directly.

The verdict line names the single strongest finding. When several items
tie at the highest severity across sub-reports, name the one from the
sub-audit listed first in the `## Sub-audits` table above (dispatch-table
order) and do not rank or comment on the others — that is a fixed merge
rule, not a re-judgment of severity, which the Anti-patterns below forbid.

**Severity → bucket mapping**: Critical → **Critical**; Medium → **Medium**; Low → **Low**; Decisions and promotion candidates → **Optional**.

## Hard rules

1. **No own checks.** If you find yourself describing a pattern to look for, you have drifted — that pattern belongs in a sub-audit's SKILL.md.
2. **Run every sub-audit** even when early ones find plenty.
3. **Merge into the four priority buckets**, keeping each item's `{audit} N` label.
4. **One verdict line at the top.**
5. **Collapse the non-actionable into one closing line.**
6. **No file paths in the master view.**
7. **No emoji.**

## After delivering the report

Stop and wait. The user picks which finding to drill into.

"explain {sub-audit} N" and "fix {sub-audit} N" route to the owning sub-audit.

## Anti-patterns (do not do these)

- **Don't define checks here.** A new concern that fits no existing sub-audit means a **new** sub-audit, added to the dispatch table.
- **Don't re-judge sub-audit findings.** You merge and re-bucket; you do not second-guess whether a finding is real.
- **Don't editorialize across sub-reports.**
- **Don't invent items the sub-audits didn't return.**
- **Don't start the daemon or a server, run pytest, or run the Gradle build.** Every sub-audit is read-only and this master inherits it.
