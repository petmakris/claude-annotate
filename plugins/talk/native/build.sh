#!/usr/bin/env bash
# Compile talk-ears and its launcher, each only when its SOURCE CONTENT changed.
#
# Content, not mtime: macOS grants Screen Recording and Microphone to the helper by path and
# code signature, and re-signing it revokes both until the owner approves again, with no error
# anywhere (the helper still runs, and hears silence). A checkout or a move bumps mtime without
# changing a byte; a hash of the source cannot be fooled that way.
#
# Signing identity: "Talk Ears Signing" (env TALK_EARS_SIGN_ID), a self-signed code-signing
# certificate in the login keychain, with the fixed identifier talk.ears, so a rebuild keeps
# the grants. Without it the build signs ad-hoc, and the grants must be added again after
# every rebuild. FORCE_REBUILD=1 rebuilds (to sign with a newly made certificate).
set -euo pipefail
[ "$(uname)" = "Darwin" ] || { echo "talk-ears builds on macOS only" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")" && pwd)"
SRC="$DIR/talk-ears.swift"
# The binaries live in one place per machine, never in a checkout: macOS ties the Screen Recording and Microphone
# grants to the binary's path and signature, so every checkout (and the plugin cache) uses this one copy.
OUT="${TALK_EARS_HOME:-$HOME/.local/share/talk-ears}"
mkdir -p "$OUT"
BIN="$OUT/talk-ears"
STAMP="$OUT/.talk-ears.srchash"
DSRC="$DIR/talk-ears-disclaim.swift"
DBIN="$OUT/talk-ears-disclaim"
DSTAMP="$OUT/.talk-ears-disclaim.srchash"

srchash() { shasum -a 256 "$1" | awk '{print $1}'; }

build_ears() {
  if [ -f "$BIN" ] && [ -f "$STAMP" ] && [ "$(cat "$STAMP")" = "$(srchash "$SRC")" ] \
     && [ "${FORCE_REBUILD:-0}" != "1" ]; then
    echo "talk-ears up to date (source unchanged)"; return 0
  fi
  # A binary that predates the stamp is adopted, not rebuilt: rebuilding would revoke its grants.
  if [ -f "$BIN" ] && [ ! -f "$STAMP" ] && [ "${FORCE_REBUILD:-0}" != "1" ]; then
    srchash "$SRC" > "$STAMP"
    echo "talk-ears: adopted the existing binary (grants kept); FORCE_REBUILD=1 to recompile"
    return 0
  fi
  echo "compiling talk-ears..."
  swiftc -O -o "$BIN" "$SRC" \
    -framework ScreenCaptureKit -framework AVFoundation -framework CoreMedia -framework IOKit
  # Not `find-identity -v`: -v means trusted, and a self-signed root is not. codesign signs with an
  # untrusted identity, and macOS keys the grant on the identity, not on its trust chain.
  SIGN_ID="${TALK_EARS_SIGN_ID:-Talk Ears Signing}"
  if security find-identity -p codesigning 2>/dev/null | grep -qF "\"$SIGN_ID\""; then
    codesign --force --sign "$SIGN_ID" --identifier talk.ears "$BIN"
    srchash "$SRC" > "$STAMP"
    echo "built $BIN"
    echo "signed with '$SIGN_ID': the Screen Recording and Microphone grants survive rebuilds"
  else
    codesign --force --sign - --identifier talk.ears "$BIN"
    srchash "$SRC" > "$STAMP"
    echo "built $BIN"
    echo "WARNING: no '$SIGN_ID' identity in the keychain; signed ad-hoc."
    echo "         macOS will ask for Screen Recording and Microphone again after every rebuild."
    echo "         Fix once: Keychain Access > Certificate Assistant > Create a Certificate:"
    echo "         name '$SIGN_ID', Self Signed Root, Code Signing, then FORCE_REBUILD=1 $0"
  fi
}

# The launcher holds no permission of its own, so ad-hoc is fine and re-signing costs nothing.
build_disclaim() {
  if [ -f "$DBIN" ] && [ -f "$DSTAMP" ] && [ "$(cat "$DSTAMP")" = "$(srchash "$DSRC")" ] \
     && [ "${FORCE_REBUILD:-0}" != "1" ]; then
    echo "talk-ears-disclaim up to date (source unchanged)"; return 0
  fi
  echo "compiling talk-ears-disclaim..."
  swiftc -O -o "$DBIN" "$DSRC"
  codesign --force --sign - "$DBIN"
  srchash "$DSRC" > "$DSTAMP"
  echo "built $DBIN"
}

build_ears
build_disclaim
