# Talk's controls, as designed and built on 12 December 2026

This folder is the reference for Talk's call page UI. When a later change moves the page away from it, compare with these screens first.

- **Final design (mock-ups):** design B, a swipe drawer with its toolbar on top and no handle, icon set 3 (Phosphor duotone, MIT), readable answers (17 px, 20 px margins, rich markdown). Petros approved it on 12 December 2026.
- **As built on Android:** Chrome on the talk-mac emulator, glasshouse 0e701ef, captured at 00:54.
- **As built on the web:** Playwright, phone and desktop, the same commit and time.

All of it was taken before the assistant mode (b780ae9) changed the page.

`shots/canvas.json` is the canvas. Build it to see the boards side by side:

    uv run -q --with "webcompanion>=1.7.1" webcompanion-canvas build plugins/talk/design/controls-2026-12-12/shots/canvas.json --out ~/.local/share/talk-design-controls

On the Mac it is served at https://webcompanion.mac.okimotus.com/s/talk-design-controls/.
