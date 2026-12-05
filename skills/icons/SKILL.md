---
name: icons
description: Find, choose, draw and embed icons and pictures from the shared icon library (clay, glossy, Fluent, Noto; 4,000+). Use whenever a mock-up, page, deck, admin tool or app needs an icon or picture, or when the user says "/icons", "pick an icon", "which icon", "draw an icon", "icon for X".
argument-hint: "[what the icon is for | pick <asks> | draw <subject> | open]"
allowed-tools: Bash(icons:*), Bash(python3 *skills/icons/icons.py:*), Read
---

# Icons

One library of pictures for every tool: a private git repo of 128 px pictures (clay and glossy drawings,
Fluent 3D, Noto 3D, Noto flat), read offline on every machine. One machine is home: it draws with Gemini,
keeps new pictures and serves the picker page. `icons` is on your PATH (this plugin's `bin/icons`);
`icons --help` lists every verb.

## What the user typed

| You type | Do |
|---|---|
| `/icons camera, wallet` | `icons find camera wallet --one-style --json`, use the best refs, name them |
| `/icons pick bank, wallet, tooth` | `icons pick "bank, wallet, tooth" --for "<what for>" --wait 3600` as a background Bash call; tell the user the link it prints |
| `/icons draw pocket watch` | `icons find "pocket watch"` first; then `icons draw "pocket watch" --style clay`, which files a request awaiting approval; give the link |
| `/icons open` | `icons open` and give the link |
| `/icons` | `icons up`, give the link |

## Rules

1. **Find before anything.** `icons find <words>` first. No browser, no catalog dump. When you must scan, `icons catalog --compact --style clay` prints `ref|name|3 keywords` per line (one style at a time, never all of it).
2. **Fewer than 3 confident hits:** say so in one line, use the best near match yourself and name the refs you used. Mark a near match as one. Offer a draw only for something really missing.
3. **`pick` only when the user asks** ("let me choose", `/icons pick`). An ordinary mock-up never opens a request for a person.
4. **Mock-ups and decks:** write `<img src="icon:<ref>?size=64">` placeholders (or `icon:<ref>` in a JS string or CSS `url()`), then run `icons embed file.html` once at the end. It ends with its own check and exits 3 if a placeholder is left. The page stays one file with data URIs. A block pushed with no file uses `icons get <ref> --as data-uri`.
5. **Never a served URL in a shared page:** it works only where the page is served.
6. **Folders** (canvas, stage, journey, an app repo): `icons export <refs> --to <folder>`. It writes `icons.lock.json` and `LICENCES.txt` beside the files; keep both.
7. **24 px or less:** clay and glossy turn to mush. `icons find --size 24` ranks flat pictures first.
8. **A pick runs in the background.** Never poll in a loop: the process ends when the user picks. Called back with a failure (a dropped ssh)? Run `icons pick --resume <id>`.
9. **Cost words:** say "about $0.28 (Gemini, estimate)". A Gemini dollar figure is a vendor bill; never put Claude usage in dollars.
10. **One look per page.** Choose one style up front (default `clay`) and pass `--style` on every `find`, or use `--one-style`. Never mix a glossy camera with a Fluent bank on one mock-up.
11. **Headless** (a detached job, `claude -p`): `pick` files the request and exits 6. Use the nearest hit it prints, keep the `icons-pending.json` it writes, list it in your progress notes; `icons apply icons-pending.json` swaps in the answers later. Never call `draw` there. A job without this plugin runs `python3 "$ICONS_CLI" ...`.
12. **A work account gets read verbs only.** If a home verb is refused, say so; do not look for a way round it.

## Drawing costs money, so a person approves it

`icons draw` from a session spends nothing: the request waits as `awaiting-approval` (exit 6) until the user
presses Draw on the page. Only that press, a `y` at a real terminal, or an app the config lists by exact name
(`auto_approve_from`) may spend. Keep a drawing with `icons keep <request> <n>`; its id comes from its English name.

One budget stands in front of every real Gemini call, whoever asks: a burst limit, day and month limits in images
and dollars (list price), a per-source limit for names outside `confirm_from`, and a switch. `icons budget` shows
where it stands. A draw at 50% of a limit warns on stderr and goes on; at 70% it needs a yes (exit 9, nothing
filed, nothing spent: ask the user, never add `--yes` for them); past 100%, or while the switch is off, the budget
is unreadable or the model has no price, it is refused (exit 8) and the text names its one remedy. A pause is open
to every session (`icons budget pause "why" --until +2h`) and so is lowering a limit. Resuming, raising a limit,
`extend` and `ask-every-time off` need a person at a terminal or on the page (exit 10 otherwise): never look for a
way round that. The ceiling and the app names live only in config.json on home.

**Every draw you run to check your own work is `ICONS_DRAW=fake icons draw ...` (or `--backend fake`).** It costs
nothing, counts against nothing and still stops at the switch. Never spend to verify.

On a machine that is not home, a draw (and a `latest` or `pick` whose answer names drafts) copies the
candidate files back into this machine's library `drafts/<request>/` over the same ssh, so a page that reads
the local library shows them; a keep pulls the local library to home's new commit.

**Test drawings, no cost.** Until home has a paid key, draws run on the `fake` backend: each candidate is the
nearest library picture, tinted and stamped TEST, made locally with no network and no key. `icons draw` says
`backend  fake` and `cost ... $0.00 (test drawings, no cost)`; the page shows "Test drawings, no cost". The
choice is home's: `ICONS_DRAW=fake|gemini`, else `draw.backend` in config.json (`fake`, `gemini` or `auto`;
`auto` is gemini only when `GEMINI_API_KEY` is set). The budget never counts test images. Keep refuses a test
drawing in the real library; `icons test-library [dir]` makes a copy with no remote, then
`ICON_LIBRARY=<copy>`. Never present a test drawing as a real one.

## Exit codes

`0` ok. `2` usage. `3` nothing found, no confident hit, or a placeholder left after embed. `4` no library, or a
library or request newer than this program. `5` home not reachable, worker down, no key, or refused on this
account. `6` a request is filed and waits for its answer. `7` page over `--budget`. `8` the budget refuses the draw:
paused, over a limit, unreadable, no price for the model, or the same drawing is already running (the JSON answer's
`code` says which, and its `budget` block holds the numbers). `9` the draw needs a yes: nothing was filed and nothing
was spent. `10` a raise, a resume or an extension needs a person at a terminal or on the page: nothing changed.

`icons doctor` has a `budget` line: red when drawing is paused, blocked, unreadable or unpriced; amber at a warning,
without a Google-side backstop, and for a month not reconciled with Google's bill.

## Names

Loaded from this repository with `--plugin-dir`, the skill is `claude-annotate:icons`; installed alone with
`/plugin install icons@claude-annotate`, it is `icons:icons`. The slash command is `/icons` either way.
