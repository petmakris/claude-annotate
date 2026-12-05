# Icons budget: the contract

The rules every surface must give the same answers to. `budget-golden.json` holds the cases: Python `decide()`, the page's JavaScript and lomem's Zod schema all assert it. Nobody edits that file to make a test pass; a design change does.

## 4. Levels: exactly how the decision is made

Limits checked together: `burst.images`, `day.images`, `day.usd`, `month.images`, `month.usd`, and the source's `per_source_day` (only for sources outside `confirm_from`).

For a request of `n` images from `source` with model price `p` (per-image fallback), on the real (gemini) backend:

1. `expected = n * p`.
2. For each limit, `after = used + n` (images) or `used + expected` (dollars). The percent is `after / cap`, rounded down for display.
3. Level of a limit:
   - ok: below `warn_pct`.
   - warn: `warn_pct` up to below `confirm_pct`.
   - confirm: `confirm_pct` up to and including 100%. For burst, anything from `confirm_pct` up, even over 100%.
   - blocked: over 100% (never for burst).
   - With `confirm_every_draw` on, every limit that would be ok or warn is confirm.
4. Hard check for dollars uses the worst case: blocked also when `used + n * p * (RETRIES+1) > cap`. So a dollar cap cannot be passed even if every retry bills. (Images do not grow with retries, so image limits use `n`.)
5. `per_source_day` is blocked at over its cap, never warn or confirm.
6. The decision is the worst level over all limits. `reasons` lists every limit at that level or worse.
7. A request is blocked whole. It is never trimmed. The answer says `fits`: the largest `n` (0 to `per_request_images`) that would not be blocked, so the message can say "Draw at most 2".
8. Integers only: dollars are kept in micro-dollars, so the edge is exact.

What each level does:

| Level | Draw goes? | What happens | Signal |
|---|---|---|---|
| ok | yes | nothing | none |
| warn | yes | CLI prints one line on stderr; page chip and banner amber | one push per (period, limit) |
| confirm | only with a yes bound to what was seen (7.4) | a call without a yes files nothing and exits 9. A request that reaches the worker without a valid yes waits as `awaiting-approval` with `needs:"confirm"`; spends nothing | one push, high priority |
| blocked | never | request fails at once, nothing reserved, code `budget_blocked` | first block per period pushes, high priority |
| off | never | same as blocked, reason is the switch, code `budget_off` | push when the switch flips |
| unreadable | never | same, code `budget_unreadable`, reason names the file, line or clock | one push, high priority |
| unpriced | never | code `budget_unpriced_model`, names the model | one push |

Edges (pinned by tests, cap 40, defaults 50 and 70): used 18, n=1 gives 47% ok. Used 19 gives 50% warn. Used 26 gives 67% warn. Used 27 gives 70% confirm. Used 39 gives 100% confirm. Used 40 gives over 100% blocked. Burst cap 16: used 16, n=1 gives 106% confirm, never blocked.

Other rules:
- A confirmation covers confirm only. `admit` re-decides on the totals at draw time. If they have risen to blocked, it blocks.
- Fake (free test) drawings: logged with `backend:"fake"`, never counted against any limit and never in dollars. They are only stopped by the switch ("off is off", so the switch can be tested for free). Today they eat 20 of the day's 40 images.
- Retries and blocked answers are priced from the per-try outcome (section 9). The most a cap can be passed by is the settle of one request. At the dollar hard check that cannot happen unless the price is wrong, and then `settle-over` is logged and pushed.
- Day and month are the local date and month in `tz`, from one `periods` helper (section 9).

## 8. The decision contract (one shape for every surface)

`icons draw --estimate --json`, `icons budget show --json`, the worker status item and the lomem routes all carry this block:

```json
"budget": {
  "state": "warn",
  "code": null,
  "text": "Month dollars at 59% after this draw ($14.92 of $25.00). Drawing goes on.",
  "reasons": [ { "limit": "month.usd", "used": 14.64, "cap": 25.00, "after": 14.92, "pct": 59, "level": "warn" } ],
  "request": { "n": 4, "model": "gemini-3.1-flash-image", "size": "1K", "est_usd": 0.276, "worst_usd": 0.828 },
  "left": { "burst_images": 14, "day_images": 26, "day_usd": 2.03, "month_images": 192, "month_usd": 10.36 },
  "fits": 4,
  "needs": null,
  "backend": "gemini",
  "switch": { "on": true, "reason": "", "by": null, "until": null, "requested": false },
  "confirm_every_draw": false,
  "resets": { "day": "2026-12-18T00:00:00+01:00", "month": "2027-01-01T00:00:00+01:00" },
  "valid_until": "2026-12-17T14:20:00+01:00",
  "can_confirm": true,
  "price": { "image_usd": 0.069, "measured_usd": 0.067, "measured_over": 201, "label": "list price" },
  "google": { "isolated": true, "quota_verified_at": "2026-12-06", "last_trueup": { "month": "2026-12", "drift_pct": 4 } },
  "problems": []
}
```

- `state`: `ok | warn | confirm | blocked | off | unreadable`.
- `code` on a refusal: `budget_off`, `budget_blocked`, `budget_unreadable`, `budget_unpriced_model`, `budget_confirm_required`, `budget_needs_person`, `duplicate_in_flight`, else `null`. The `code` in the JSON body is authoritative; exit codes are a convenience.
- Exit codes of the CLI: 8 refused (off, blocked, unreadable, unpriced, duplicate), 9 needs a yes (nothing filed, nothing spent), 10 needs a person (a raise or resume without a terminal). 5, 6 and 7 are unchanged: 5 home or ssh not reachable, 6 a request is filed and waits, 7 embed over `--budget`. A caller can tell "ssh to main failed" from "blocked by budget".
- `valid_until` is the earliest instant any decision can change: next day or month reset, the instant the oldest burst row leaves the window, a pause `until`, an extension end, a `confirm_every_draw` end.
- Request items carry `code`, `needs` and `budget`, so the page and lomem never parse text.
- lomem route: `IconsCliError` and `run()` keep the parsed JSON body on a non-zero exit (today it is discarded). The route maps by `code`: off and blocked 429, unreadable and unpriced 503, confirm and duplicate 409, needs person 403. Body `{code, message, budget}`.
- A golden file `I/contract/budget-golden.json` (about 40 cases: inputs and the exact decision, one case per code and exit code) is asserted by Python `decide()` and the CLI, by page JS and by lomem's Zod. Same pattern as `golden-search.json`; lomem copies it with a recorded sha256.

## 11. Warning texts (exact, so every surface says the same)

| State | Text |
|---|---|
| warn | `{Limit} at {pct}% after this draw ({after} of {cap}). Drawing goes on.` |
| confirm | `{Limit} would reach {pct}% ({after} of {cap}). Say yes to draw.` |
| confirm, every draw | `Ask-every-time is on{until}. Say yes to draw.` |
| blocked, images | `Not drawn. {Limit}: {used} of {cap} used. {fit}. Nothing was spent.` |
| blocked, dollars | `Not drawn. {Limit}: {used} of {cap} used; this draw needs up to {worst} with retries. {fit}. Nothing was spent.` |
| blocked, source | `Not drawn. {source} used {used} of {cap} images today. Raise it on the page (Budget, By source). Nothing was spent.` |
| burst | `{n} images in the last {m} minutes. Say yes to go on, or try again in {t} minutes.` |
| off | `Not drawn. Drawing is paused: {reason}{until}. Resume on the page or at a terminal. Nothing was spent.` |
| pause requested | `Pause requested. A draw is in flight and will finish; nothing else will start.` |
| unreadable | `Not drawn. The budget file cannot be read ({why}). Run icons budget repair at a terminal. Nothing was spent.` |
| unpriced | `Not drawn. No price for {model} at {size}. Add it on the Rules card. Nothing was spent.` |
| duplicate | `Not drawn. The same drawing is already running ({id}). Nothing more was spent.` |

`{fit}` is "Draw at most {fits} instead, or raise the {limit} on the page" or "Nothing fits until {resets}". Limit names: Burst, Day images, Day dollars, Month images, Month dollars. Every blocked text names its one remedy and where it lives.

### 3.1 The budget item protocol (ruling R8, fixed here so A and B agree)

Page to worker: an `ans-<id>` item, `id` from the page's id generator (`r-` plus 4 hex):

```json
{"action": "budget", "op": "pause", "args": {"reason": "too many tests", "until": "tomorrow"}, "at": "2026-12-17T13:12:03Z", "nonce": "9f1c2a", "from": "page"}
```

| op | args | Looser than before? |
|---|---|---|
| `set` | `{key, value}`, keys as `icons budget set` | decided by comparing old and new |
| `pause` | `{reason, until}`, `until` is `none`, `+2h` or `tomorrow` | no |
| `resume` | `{}` | yes |
| `extend` | `{images, usd}` for today | yes |
| `ask-every-time` | `{on, until}` | off is looser |
| `refresh` | `{}` | no |
| `confirm`, `cancel` | `{request}` the parked item | confirm spends |

Worker to page: `req-<id>` with `{"kind": "budget", "state": "ready" | "failed", "result": {...}, "code": null | "budget_needs_person" | "budget_above_ceiling" | "budget_invalid", "error": null | "text"}`. The page re-reads `status`. A repeated identical Pause has a new `id` and `nonce`, so it is never skipped as handled.

## 27. Rulings made while writing the plan (they bind the builders; each replaces any older line of this file)

Each came from running a reference `decide()` against sections 4, 10 and 11 (`contract/reference_decide.py`, 41 cases in `contract/budget-golden.json`) or from reading the code and tools the plan touches.

| # | Ruling | Why |
|---|---|---|
| R1 | When several limits share the worst level, the text names the one with the highest percent (ties: burst, day images, day dollars, month images, month dollars). `reasons` is sorted the same way. | Section 10's sample names month dollars (59%) although month images is also at warn (53%). |
| R2 | The blocked remedy reads `raise the {day or month} cap on the page`, never `raise the {limit}`. | Section 10's samples and every mock-up say "raise the month cap"; section 11's template said `{limit}`. |
| R3 | `Nothing fits until` names the latest reset among the blocked limits (month beats day). | A day reset is a lie when the month is also full. |
| R4 | A draw at $24.78 used, n=1 is a confirm (99%), not "ok". Blocked starts when `used + n x price x 3 > cap`. | Section 19 test 1 said "ok"; 24.849 of 25.00 is 99%, above the 70% line. |
| R5 | The `google` block (project, isolated, tier, quota_verified_at, currency, alert, cap) lives in `config.json`, written by the backstop job (a hand edit on main), not in `budget.json`. | `isolated: true` unlocks raising up to the ceiling, so it sits behind the same hand edit as the ceiling (principle 4). The app can never write it. |
| R6 | The worker reads the push address from `config.json` key `notify` (`{url, topic}`), which the machine setup fills in. `budget.json` `notify.topic` overrides the topic. No address: no push, `push sent:false` logged. | The public plugin must not read the machine setup's files (`notify.py`). |
| R7 | `@schedule` has no monthly kind (`once`, `every`, `daily`, `weekly` in `lib/scheduled.py`). The reconciliation is one `--daily 07:00` job that runs `apps/icons/trueup-due`, which starts the one-job Lungo plan only when last month has no row in `budget-reconcile.jsonl`, it is the 3rd or later, and no such plan runs. A missed day catches up the next day. | A due-check is safer than a new schedule kind and still never polls an outside system. |
| R8 | A page budget action is an `ans-<id>` item `{action: "budget", op, args, at, nonce, from: "page"}` with `id` from `new_id()`. The worker's control thread answers by writing `req-<id>` `{kind: "budget", state: "ready" or "failed", result, code, error}`. Ops: `set`, `pause`, `resume`, `extend`, `ask-every-time`, `refresh`, `confirm`, `cancel`. | Reuses the page-writes-ans, worker-writes-req rule (requests.py): no new state, no shared write. |
| R9 | Burst's confirm text counts the images of the window including this draw, and `{t}` is the window minus the age of its oldest row, at least 1. | Needed to pin the text. |
| R10 | The one smoke draw (about $0.07) and the backend flip both wait for the owner's word. Everything in the Google setup that spends nothing runs at once. | A real draw is only a person's tap. |
| R11 | The Google setup runs on the home machine, where `gcloud` and `bq` are signed in as the billing owner. | Read live when the setup runs. |
| R12 | The page's Yesterday tile reads 12, so the History series swaps its two bars: 15 Dec 25, 16 Dec 12 (total 208). Mock-up 01 and the series above are changed. | The design and the first mock-up disagreed. |
| R13 | `icons find` and `icons draw --estimate` read prices from constants in `budget.py` (`DEFAULT_PRICES`), not from `budget.json`, because `find` runs offline on every machine. `budget.json` holds the editable copy the worker uses to decide. | `search.py` prints a cost in its asks today and has no budget file on a Mac. |
| R14 | A page `refresh` ask and every budget action leave `valid_until` correct; the worker rewrites the status item after each. A status older than `valid_until` shows `updated HH:MM` and enables Draw (the worker still decides). | Section 12, kept; stated once for the test. |
