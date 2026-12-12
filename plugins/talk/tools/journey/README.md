# Talk's screens on one canvas

Takes every screen of Talk's web page from three sources and shows them on one canvas you can pan, zoom and pin comments on.
Every board has up to three shots side by side:

| Shot | Source |
|---|---|
| Phone | Playwright's Chromium at 390×844, touch |
| Android | the real Chrome of the Android emulator `talk-mac`, with real taps, typing and the on-screen keyboard |
| Desktop | Playwright's Chromium at 1440×900 |

All shots are in the light theme.

    uv run plugins/talk/tools/journey/capture.py                      # every board, every source, about 5 minutes
    uv run plugins/talk/tools/journey/capture.py keyboard             # one group again; the other boards keep their last shots
    uv run plugins/talk/tools/journey/capture.py --journey android    # the Android journey (Chrome on the emulator), canvas talk-android
    uv run plugins/talk/tools/journey/capture.py --journey web        # the web journey (Playwright, phone and desktop), canvas talk-ui
    uv run plugins/talk/tools/journey/capture.py --only layers/01-settings --source playwright --phone-only --open

The canvas is https://webcompanion.mac.okimotus.com/s/talk-ui/ (a webcompanion session of kind `canvas`, slug `talk-ui`). Its
comments are answered by the Claude session that ran `webcompanion-canvas attach talk-ui` and watches it.

## What it does

1. Starts this checkout's own Talk server on a free port, never 8766 and never the machine's service, through
   `plugins/talk/tools/talk_render/serve.py` with the silent speech engine. Everything it keeps is in `~/.local/share/talk-journey/work/_run`.
2. Answers with `fake_claude.py` instead of Claude. It answers at once, by a word in the message: `slow` works for a few seconds
   first, `long` gives a list and code, `ask` ends with a question card, `refine` gives a prompt card.
3. Runs a stand-in persona, Mandy, on a local port, so the Claude/Mandy switch and a persona's answer show.
4. Walks the page in Playwright's Chromium, with a fake camera and microphone, at phone and desktop size.
5. Walks it again in Chrome on the emulator `emulator-5590` (AVD `talk-mac` in `~/Library/Android/sdk`):
   - It reuses the emulator when it runs and leaves it running. When it is not running, the script boots it and stops it at the end.
   - Chrome reaches the scratch server through `adb reverse` on `http://localhost:<port>`, which counts as secure for the microphone.
   - The page is read through Chrome DevTools (`adb forward … localabstract:chrome_devtools_remote`).
   - Taps and typing go through `adb shell input`, so the real keyboard comes up, and Chrome's microphone sheet is answered with
     a tap on Allow.
   - Each shot is `adb exec-out screencap`, the whole screen uncropped.
   - The tab it opens is closed at the end.
   - With no emulator reachable the Android source is skipped with one line, and the other sources still run.
6. Takes each board's shots into `~/.local/share/talk-journey/work/shots` and builds the canvas into
   `~/.local/share/talk-journey/canvas`.

## Boards

| Group | Boards |
|---|---|
| start | home; home with a persona chosen |
| keyboard | tapping into the field; typing (the drawer opens); a long message growing the drawer; a swipe up to full screen and Back leaving a draft (phone and Android); sent with Enter; typing with an answer shown. Desktop only: Shift+Enter, Escape closes a layer, arrow keys move a sentence, Space plays, ? opens the keys sheet |
| conversation | Claude working; question and answer; answer playing; long answer with code; question card; refined prompt card; a persona's answer |
| listening | hands-free cover; words while speaking; recording by hand; camera window |
| layers | settings; settings scrolled; voices list; keyboard shortcuts (desktop); the tools behind +; calls list |
| notes | notes list; a past note |
| errors | error toast; call ended |

A board that could not be reached is listed in the canvas's notes and in `canvas/skipped.json`. Known ones:
- **Voices list:** never shows, because the silent engine has no voices.
- **Calls list:** its button shows only while another note needs you. Usually that is true only on the desktop pass.
- **The keyboard on Android:** the `talk-mac` AVD has a hardware keyboard (`hw.keyboard=yes`, so the Mac's keyboard types into
  it). Gboard therefore shows only its small floating toolbar, not the full keyboard. `hw.keyboard=no` in the AVD's `config.ini`
  gives the full keyboard from the next boot.

The shots are the page as drawn. No state is faked except two, which call the page's own functions: the words heard while
speaking (`showHeard`) and the error toast (`showError`).
