---
name: side
description: Show this session's replies as blocks in a window beside the terminal (result, needs you, timeline, jobs, table, code, buttons), and take the person's answers from buttons. Use when the user says "/side", asks for the side window, or a side window is already open for this session.
user-invocable: true
---

# /side: the reply beside the terminal

A trial (7 December 2026). One file, `side.py`, standard library only. One server on port ${user_config.side_port} holds every
session's channel; the page is `${user_config.side_url_base}/c/<channel>`. Both are plugin settings (`side_port`, `side_url_base`), handed to `side.py` as `SIDE_PORT` and `SIDE_URL_BASE`; a variable already set wins. If they read as placeholders, the port is 8782 and the address is the server's own local one. To remove it: delete this folder, its
devdomains route (`@devdomains remove side`) and its tools.json entry.

## Start

1. The channel is the session's fleet name, or a short slug of the topic.
2. `python3 "$SKILL_DIR/side.py" up --ch <channel>` prints the `Link`. Give it whole.
3. Arm the doorbell with `run_in_background: true`: `python3 "$SKILL_DIR/side.py" wait --ch <channel>`. It exits
   with `SIDE_ANSWER <text>` when the person presses a button or sends typed text. Treat that text as the person's
   message, answer it, and arm the doorbell again.

## Every reply while the window is open

- The terminal gets one line: the result, and "→ side window" when the window holds more.
- The window gets the reply as a turn: `python3 "$SKILL_DIR/side.py" show --ch <channel> <<'EOF' ... EOF`.
- A one-line answer needs no turn.
- Use only the blocks below, the same way each time, so the eye learns where things sit. Open with `result`, then
  `needs`. End with `buttons` when an answer from the person moves the work on.

## A turn

`{"line": "short summary for the history", "blocks": [ ... ]}`. Text fields take `**bold**` and `` `code` ``.
A state is one of `ok`, `fail`, `run`, `wait`, `you`, `info`.

| kind | fields | width |
|---|---|---|
| result | `state`, `title`, `text`, `numbers: [{value, label}]` | full |
| needs | `text`, or null for "Nothing needs you" | full |
| numbers | `title`, `items: [{value, label}]` | half |
| timeline | `title`, `items: [{t, state, text}]` | half |
| compare | `title`, `before: {value, label}`, `after: {value, label}` | half |
| list | `title`, `items: [{state, text}]` | half |
| jobs | `title`, `rows: [{name, text, state, pct?, label?}]` | full |
| table | `title`, `head: []`, `rows: [[]]` | full |
| code | `title`, `text` | full |
| text | `title`, `text` | full |
| flow | `title`, `nodes: [{title, text, state}]`, `links: [{text, state}]` (one between each pair), `note` | full |
| buttons | `title`, `items: ["answer", ...]`, `free: false` to hide the text box | full |

Half-width blocks sit two to a row; `"wide": true` makes one full width. Older turns fold into one line each.
