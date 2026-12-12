# talk-ears

The Mac's ears for Talk's meeting mode: one ScreenCaptureKit stream with `capturesAudio` (everything the Mac
plays, whatever the output device) and `captureMicrophone` (the room and your own voice), macOS 15 or later.
No virtual audio device. `skills/talk/talk_ears.py` reads it.

    talk-ears --stream [--mic UID] [--exclude-bundle ID]...   16 kHz mono s16le PCM on stdout, system + mic summed
    talk-ears --selftest                                      exit 0 when both grants hold, else a reason on stderr

On stderr: `LEVEL sys=<rms> mic=<rms>` about 5 times a second, `ERROR <words>` on a failure. SIGINT, SIGTERM or a
closed stdout stop it with exit 0.

The stream is tied to a display, though only its sound is wanted. The helper picks the built-in display first, then the
main one, then any (12 December 2026: unplugging a monitor the helper captured hung the display driver). When the stream
dies (a display sleeps or is unplugged, the system sleeps), the helper keeps running, says `ERROR stream stopped` and
starts the stream again only after the displays have been quiet for 5 s. It holds a display-sleep assertion while it listens.

## Build

    plugins/talk/native/build.sh

Compiles `talk-ears` and `talk-ears-disclaim` into one place per machine, `~/.local/share/talk-ears/`
(`TALK_EARS_HOME`), never into the checkout: the grants are tied to the binary's path, so every checkout and the
plugin cache use that one copy. It compiles only when a source's hash changed, since re-signing costs the
grants. `FORCE_REBUILD=1` rebuilds.

## Always start it through the launcher

`talk-ears-disclaim talk-ears --stream`: the launcher spawns the helper with the private
`responsibility_spawnattrs_setdisclaim`, so macOS asks about the helper and not about its parent (Python).
Without it the grant lands on the interpreter, which an upgrade replaces, and capture goes silent with no error.
`TALK_EARS_BIN` names another helper; the launcher sits beside it.

## Signing and grants

macOS keys the Screen Recording and Microphone grants on the signing identity. `build.sh` signs with the
self-signed code-signing certificate `Talk Ears Signing` (env `TALK_EARS_SIGN_ID`) and the identifier
`talk.ears`, so a rebuild keeps them. Without the certificate it signs ad-hoc and prints a warning: the grants
then stop matching after every rebuild. Make the certificate once: Keychain Access > Certificate Assistant >
Create a Certificate > name `Talk Ears Signing`, Self Signed Root, Code Signing, login keychain; then
`FORCE_REBUILD=1 plugins/talk/native/build.sh`.

A bare executable gets no prompt, so add the grants by hand: System Settings > Privacy & Security > Screen
Recording > **+** > Cmd-Shift-G > `~/.local/share/talk-ears/talk-ears` > on; the same under Microphone. A row that shows
granted while capture is refused is stale: remove it with **-** and add it again. Check:
`~/.local/share/talk-ears/talk-ears-disclaim ~/.local/share/talk-ears/talk-ears --selftest`.
