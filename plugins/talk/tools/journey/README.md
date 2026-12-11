# Talk's screens on one canvas

Takes every screen of Talk's web page at phone size (390×844) and desktop size (1440×900), a few of them dark as well, and shows
them on one canvas you can pan, zoom and pin comments on.

    uv run plugins/talk/tools/journey/capture.py                 # every board, about 2 minutes
    uv run plugins/talk/tools/journey/capture.py conversation    # only one group again; the other boards keep their last shots
    uv run plugins/talk/tools/journey/capture.py --only layers/01-settings --phone-only --open

The canvas is https://webcompanion.mac.okimotus.com/s/talk-ui/ (a webcompanion session of kind `canvas`, slug `talk-ui`). Its
comments are answered by the Claude session that ran `webcompanion-canvas attach talk-ui` and watches it.

## What it does

1. Starts this checkout's own Talk server on a free port, never 8766 and never the machine's service, through
   `tools/talk_render/serve.py` with the silent speech engine. Everything it keeps is in `~/.local/share/talk-journey/work/_run`.
2. Answers with `fake_claude.py` instead of Claude. It answers at once, by a word in the message: `slow` works for a few seconds
   first, `long` gives a list and code, `ask` ends with a question card, `refine` gives a prompt card.
3. Runs a stand-in persona, Mandy, on a local port, so the Claude/Mandy switch and a persona's answer show.
4. Walks the page in Playwright's Chromium with a fake camera and microphone, takes each board's shots into
   `~/.local/share/talk-journey/work/shots`, and builds the canvas into `~/.local/share/talk-journey/canvas`.

## Boards

| Group | Boards |
|---|---|
| start | home, home with a persona chosen |
| conversation | Claude working, question and answer, answer playing, long answer with code, question card, refined prompt card, a persona's answer |
| listening | hands-free cover, words while speaking, recording by hand, camera window |
| layers | settings, settings scrolled, voices list, keyboard shortcuts (desktop), calls list |
| notes | notes list, a past note |
| errors | error toast, call ended |

A board that could not be reached is listed in the canvas's notes and in `canvas/skipped.json`. Two are known:
- The voices list never shows, because the silent engine has no voices.
- The calls list shows only on the desktop pass. Its button appears only while another note needs you, and on the phone pass
  none does.

The shots are the page as drawn: no state is faked except the words heard while speaking (`showHeard`) and the error toast
(`showError`), which call the page's own functions.
