// ---- the player --------------------------------------------------------
// A note's audio lives under its own address, /c/<id>. The page's address is not always that: a note made while a layer was
// open (the microphone sheet) is written over the layer's step, and closing the layer goes back to the step before, Talk's
// plain address (the X7, 12 December 2026: "Cannot play this audio file").
function audioUrl(path) {
  const here = location.pathname.replace(/\/$/, "");
  return (CFG.call && !here.startsWith("/c/") && !here.startsWith("/n/") ? "/c/" + CFG.call : here) + "/" + path;
}
function setSrc(path) { const url = audioUrl(path); if (audio.dataset.src !== url) { tl("src", {to: url.split("/").slice(-1)[0], why: "setSrc"}); audio.src = url; audio.dataset.src = url; } }
// Why a play() was refused: only a NotAllowedError is the browser blocking playback; a pause before playback
// starts (AbortError) is nothing; anything else is the file or the player, and says so.
function playFailed(err) {
  const name = err && err.name;
  if (name === "AbortError") return;
  if (name === "NotAllowedError") showError(tr("pl.blocked"));
  else if (name === "NotSupportedError") { audioFailed = current ? current.id : null; showError(tr("pl.unsupported")); }
  else showError(err && err.message ? tr("pl.failed.why", {why: err.message}) : tr("pl.failed"));
}
// The audio element could not load its file (gone, damaged, the connection dropped): said so, with Retry.
audio.addEventListener("error", () => {
  if (!current || !audio.dataset.src) return;
  const code = audio.error && audio.error.code;
  audioFailed = current.id;
  showError(code === 2 ? tr("pl.load.net") : code === 3 ? tr("pl.load.bad")
    : code === 4 ? tr("pl.load.missing") : tr("pl.load"));
});
audio.addEventListener("loadeddata", () => { if (audioFailed !== null) { audioFailed = null; showError(""); } });
function retryAudio() {
  const e = current; audioFailed = null; showError("");
  if (!e) return;
  const at = audio.currentTime || 0;
  tl("src", {to: String(e.audio).split("/").slice(-1)[0], why: "load", answer: e.id, play: !!arguments[1]});
  audio.src = audioUrl(e.audio); audio.dataset.src = audioUrl(e.audio);
  if (audio.load) audio.load();
  if (at) audio.currentTime = at;
  audio.playbackRate = speed;
  audio.play().catch(playFailed);
}
// An answer can be played once its first audio is there: whole (`ready`), or still being made (`streaming`, Azure), when it plays
// from an address that streams it while the rest is made.
const playable = e => !!e && (e.speech === "ready" || (e.speech === "streaming" && !!e.audio));
// An answer that started while it was made plays from the address that streams it. Once it is whole, a seek, a jump, a
// replay or Play after a pause goes to the finished file, which can be sought in; the place in it is kept.
function wholeSrc() {
  if (!current) return;
  const e = view.entries.find(x => x.id === current.id) || current;
  if (e.speech !== "ready" || !e.audio || audio.dataset.src === audioUrl(e.audio)) return;
  const at = audio.ended ? 0 : audio.currentTime || 0, playing = !audio.paused && !audio.ended;
  tl("src", {to: String(e.audio).split("/").slice(-1)[0], why: "whole", answer: e.id});
  audio.src = audioUrl(e.audio); audio.dataset.src = audioUrl(e.audio);
  if (at) audio.currentTime = at;
  audio.playbackRate = speed;
  if (playing) audio.play().catch(playFailed);
}
function load(e, play) {
  current = e; cueSync = true;
  if (play) stopCue();   // an answer starts: an acknowledgement or a status line still sounding stops
  if (queued && queued.id === e.id) queued = null;
  setSrc(e.audio);
  audio.playbackRate = speed; audio.preservesPitch = true;
  // A pause before playback starts (another call took the floor) rejects with AbortError: not a block.
  if (play) audio.play().catch(playFailed);
  if ("mediaSession" in navigator) navigator.mediaSession.metadata = new MediaMetadata({title: tr("s.answer", {n: e.n || ""}), artist: "Claude", album: CFG.topic});
  paintAll();
}
// One page of a call speaks. Two pages of one call (a laptop and the TV) would otherwise both start each
// answer. The server holds the claim: POST /api/player {page, take} names the page that plays, /api/state
// carries it as `player`, and this page plays only when `player` is its own id. A page that opens claims
// it when nobody holds it; one where the user presses play takes it (the other pauses at its next poll).
// When the claim cannot be made (an older server, the request failed) the page falls back to a lock in
// this origin's storage, renewed while it plays: pages on other devices do not share it.
// The id is kept in this tab's session storage: a reload is the same page, so its claim is still its own and the
// open claim succeeds; a new tab has no entry and gets an id of its own (and sees "Playing on another screen").
// A browser's Duplicate tab copies the session storage, so the copy would share its source's id and both pages would
// count as the holder. So a page asks the call's other pages on a BroadcastChannel before it uses its id: a live page
// that holds the same id answers, and the asking page draws a fresh id and keeps that instead. A reload has no such
// page (the old one is gone), so it keeps its id; with no BroadcastChannel nothing is asked.
const PAGE_KEY = "talk.page." + CFG.call, PAGE_ASK_MS = 150;
const newPageId = () => Math.random().toString(36).slice(2, 10);  // this page among the call's pages (live mode too)
let PAGE_ID = (() => {
  try { const kept = sessionStorage.getItem(PAGE_KEY); if (kept) return kept; } catch {}
  const id = newPageId();
  try { sessionStorage.setItem(PAGE_KEY, id); } catch {}
  return id;
})();
const pageIdSettled = (() => {
  if (!("BroadcastChannel" in window)) return Promise.resolve();
  let ch, nonce = newPageId(), settled = false, done;
  try { ch = new BroadcastChannel("talk-page-" + CFG.call); } catch { return Promise.resolve(); }
  const finish = () => { if (!settled) { settled = true; done(); } };
  ch.onmessage = ev => {
    const m = ev.data || {};
    if (m.id !== PAGE_ID || m.nonce === nonce) return;
    if (m.t === "who") ch.postMessage({t: "mine", id: PAGE_ID, to: m.nonce, nonce});  // the same id: the asker is the copy
    else if (m.t === "mine" && m.to === nonce && !settled) {
      PAGE_ID = newPageId();
      try { sessionStorage.setItem(PAGE_KEY, PAGE_ID); } catch {}
      finish();
    }
  };
  return new Promise(res => { done = res; ch.postMessage({t: "who", id: PAGE_ID, nonce}); setTimeout(finish, PAGE_ASK_MS); });
})();
const LOCK_KEY = "playing." + CFG.call, LOCK_MS = 3000;
let claimOk = false;        // the server answered a claim: its holder is the truth, the storage lock is not used
let holder = null;          // the page the server says plays: an id, or null when none
let claimLost = false;      // a claim never reached the server: asked again when the server is back, or this page would never hear that another plays
let tookAt = 0;             // when this page last took the claim: a poll older than that cannot say otherwise
async function claimPlayer(take) {
  if (!CFG.token) return;   // the page with no call plays nothing
  await pageIdSettled;
  const sent = Date.now();
  try {
    const r = await api("/api/player", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({page: PAGE_ID, take: !!take})});
    if (!r.ok) throw new Error("HTTP " + r.status);
    const b = await r.json();
    if (b && (b.player === null || typeof b.player === "string")) { claimOk = true; holder = b.player; if (take) tookAt = sent; return; }
  } catch (err) { claimLost = true; /* the lock below stays the fallback */ }
  claimOk = false;
}
// Closing or reloading the page that holds the voice gives it up at once, so the next page of the call (the same
// tab after a reload) never waits for the server's timeout. A request that outlives the page: fetch with keepalive,
// since sendBeacon cannot carry the token header.
// Every page of the call says it is leaving: the server stops counting what it said about its width (stage_now), and only the holder's
// release gives the voice up.
window.addEventListener("pagehide", () => {
  if (!CFG.token) return;
  try { api("/api/player", {method: "POST", keepalive: true, headers: {"Content-Type": "application/json"}, body: JSON.stringify({page: PAGE_ID, release: true})}).catch(() => {}); } catch {}
});
function takeVoice() { if (claimOk) { holder = PAGE_ID; tookAt = Date.now(); } claimPlayer(true); }
// A poll's `player`: another page took the voice, so this page stops playing and says so.
function seeHolder(p) {
  if (claimLost && p !== undefined) { claimLost = false; claimPlayer(false); return; }
  if (!claimOk || p === undefined || Date.now() - tookAt < 3000) return;
  holder = p;
  if (p === null) { claimPlayer(false); return; }
  if (p !== PAGE_ID && !audio.paused) { elsewhere = true; audio.pause(); paintAll(); }
}
function playingElsewhere() {
  if (claimOk) return holder !== null && holder !== PAGE_ID;
  const l = store.get(LOCK_KEY, null);
  return !!l && l.id !== PAGE_ID && Date.now() - l.at < LOCK_MS;
}
function holdPlayLock() { store.set(LOCK_KEY, {id: PAGE_ID, at: Date.now()}); }
function dropPlayLock() { const l = store.get(LOCK_KEY, null); if (l && l.id === PAGE_ID) store.set(LOCK_KEY, null); }
setInterval(() => { if (!audio.paused && !audio.ended) holdPlayLock(); }, 1000);
audio.addEventListener("play", () => { elsewhere = false; holdPlayLock(); });
for (const ev of ["pause", "ended"]) audio.addEventListener(ev, dropPlayLock);
let elsewhere = false;      // a new answer was not played here: another page of this call holds the voice
let queued = null;          // a new answer that came while another played: it starts when that one ends
// The user said or typed something after entry `at`. A line the talker answered alone, or still decides on (`talker_held`),
// is not moving on: live chatter never keeps the session's answer to an earlier turn from being read.
function userMovedOn(at) { return view.entries.slice(at + 1).some(x => x.who === "you" && !x.withdrawn && !x.talker_held); }
function startQueued() {
  if (!queued || stopped) return;   // an answer waiting at a question keeps the next one waiting
  const e = view.entries.find(x => x.id === queued.id) || queued; queued = null;
  const at = view.entries.findIndex(x => x.id === e.id);
  if (at < 0 || e.superseded || userMovedOn(at)) { paintAll(); return; }
  if (userBusy() || recorder || !autoplay) { paintAll(); return; }
  if (playingElsewhere()) { elsewhere = true; load(e, false); paintAll(); return; }
  load(e, true); paintAll();
}
audio.addEventListener("ended", () => { setTimeout(startQueued, 0); });
// ---- the voice's flight recorder: the last TL_MAX things that happened to the voice and the microphone, each [ms since the
// page opened, what, details]. Every audio.pause() records who called it (a short stack), so a pause with no caller is the
// browser's own (the headset, the system, the media keys). An early stop sends the whole record with its trace (`traceStop`).
const TL = [], TL_MAX = 80;
let tlPauseBy = "", tlPauseAt = 0;
function tl(kind, data) {
  TL.push([Math.round(performance.now()), kind, data === undefined ? null : data]);
  if (TL.length > TL_MAX) TL.shift();
}
const tlSrc = () => (audio.currentSrc || audio.dataset.src || "").split("/").slice(-1)[0];
const tlAt = () => [+(audio.currentTime || 0).toFixed(2), +(isFinite(audio.duration) ? audio.duration : 0).toFixed(2)];
if (typeof audio.pause === "function") {
  const nativePause = audio.pause.bind(audio);
  audio.pause = () => {
    tlPauseBy = (new Error().stack || "").split("\n").slice(2, 6).map(s => s.trim().replace(/^at /, "").replace(/https?:\/\/[^/]+\/static\//g, "")).join(" < ");
    tlPauseAt = performance.now();
    tl("pause()", {by: tlPauseBy, at: tlAt()});
    return nativePause();
  };
}
if (typeof HTMLMediaElement !== "undefined") {
  const ct = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, "currentTime");
  if (ct && ct.set) Object.defineProperty(audio, "currentTime", {configurable: true, get() { return ct.get.call(this); },
    set(v) { tl("seek", {from: +(ct.get.call(this) || 0).toFixed(2), to: +(+v || 0).toFixed(2)}); ct.set.call(this, v); }});
}
for (const ev of ["play", "playing", "waiting", "stalled", "ended", "emptied", "error", "abort", "seeked", "durationchange", "volumechange", "ratechange"])
  audio.addEventListener(ev, () => tl("a." + ev, {at: tlAt(), src: tlSrc(), vol: audio.volume, ready: audio.readyState, net: audio.networkState}));
document.addEventListener("visibilitychange", () => tl("page." + document.visibilityState));
// An answer whose voice stops before its end says why: a `trace:` line in the server log and the whole record in trace.jsonl
// beside it, so a cut seen on a real device can be explained: who paused it, what the microphone heard, what the server said.
function traceStop(kind) {
  const len = audio.duration, at = audio.currentTime;
  if (!current || !isFinite(len) || len - at < 0.15) return;
  const by = kind === "pause" ? (performance.now() - tlPauseAt < 1000 ? tlPauseBy : "browser") : "";
  const e = view.entries.find(x => x.id === current.id) || current;
  api("/api/trace", {method: "POST", keepalive: true, headers: {"Content-Type": "application/json"}, body: JSON.stringify({
    kind, answer: current.id, at: +at.toFixed(2), length: +len.toFixed(2), speech: e.speech, src: (audio.currentSrc || "").slice(-24),
    held: held ? {paused: held.paused} : null, live: typeof live !== "undefined" && !!live,
    speaking: !!(typeof live !== "undefined" && live && live.speech), elsewhere, queued: queued ? queued.id : null,
    volume: audio.volume, visible: document.visibilityState, by, readyState: audio.readyState, networkState: audio.networkState,
    error: audio.error ? audio.error.code : null, page: typeof PAGE_ID !== "undefined" ? PAGE_ID : "", ua: navigator.userAgent, record: TL.slice()})}).catch(() => {});
}
audio.addEventListener("pause", () => traceStop("pause"));
audio.addEventListener("emptied", () => traceStop("replaced"));
function maybeAutoplay() {
  const fresh = view.entries.filter(e => e.who === "claude" && playable(e) && !seen.has(e.id) && !meetingHeld(e));   // a meeting answer waits for the room to go quiet (state `release`)
  if (!fresh.length) return;
  for (const e of fresh) seen.add(e.id);
  // An answer to a question the user has since replaced or added to is kept unspoken (the server never read it aloud): it
  // plays only when the reader asks for it (playAnyway), never by itself and never into the queue.
  const asked = fresh.find(e => e.superseded && e.id === playAnywayId);
  if (asked) { playAnywayId = null; readerPlays(asked); takeVoice(); load(asked, true); return; }
  const last = fresh.filter(e => !e.superseded).pop();
  if (!last) return;
  // The rest of an answer whose first sentence (reply --first) came in the same poll: the first sentence plays, the rest after it.
  // Or it came before and still waits to be said (the tab hidden, the user talking, another answer playing).
  const waits = last.follows !== undefined && [queued && queued.id, deferred && deferred.id, hiddenHeld].includes(last.follows);
  const lead = last.follows !== undefined ? (waits ? view.entries : fresh).find(e => e.id === last.follows) || null : null;
  // An answer the user has already spoken or typed past (its voice was still being made) never starts by
  // itself: it would play the old board after they moved on, and hold the player from the newer answer.
  const at = view.entries.findIndex(e => e.id === last.id);
  if (userMovedOn(at)) return;
  // Only the call the user is talking in reads new answers aloud; another call's wait, marked new.
  const mine = !view.floor_call || view.floor_call === CFG.call;
  if (userBusy()) { if (mine && autoplay) { deferred = lead || last; restAfter = lead ? last : null; } return; }  // played once they are done (settle)
  // An answer that comes while another plays waits its turn: it is announced in the foot and starts at the end.
  if (current && !audio.paused && !audio.ended) { if (mine && autoplay) queued = lead || last; if (lead && mine && autoplay) restAfter = last; return; }
  // A tab out of sight never starts talking: the answer waits in the player and plays when the tab is back. Hands-free is the
  // exception: the tab need not be in front there, and with the screen off (the page hidden) the answer is spoken at once.
  const away = document.visibilityState === "hidden" && !hf;
  const other = mine && autoplay && !recorder && playingElsewhere();
  elsewhere = other;
  hiddenHeld = away && autoplay && !recorder && mine && !other ? (lead || last).id : null;
  const go = autoplay && !recorder && mine && !away && !other;
  load(lead || last, go);
  if (lead && (go || hiddenHeld !== null)) queued = last;
}
let restAfter = null;       // the rest of an answer queued behind its own first sentence, itself queued behind another answer
audio.addEventListener("ended", () => { if (restAfter && !queued) { queued = restAfter; restAfter = null; } });
let hiddenHeld = null;      // the id of a new answer that came while the tab was hidden: it plays when the tab is seen
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "visible" || hiddenHeld === null) return;
  const id = hiddenHeld; hiddenHeld = null;
  if (!current || current.id !== id || !audio.paused || audio.ended || audio.currentTime !== 0 || recorder) return;
  // Meanwhile another page of the call, or another call, may have taken the voice; and a user who is talking hears it once they are done.
  if (view.floor_call && view.floor_call !== CFG.call) return;
  if (playingElsewhere()) { elsewhere = true; paintAll(); return; }
  if (userBusy()) { deferred = current; return; }
  audio.play().catch(playFailed);
});
// ---- the word being said ------------------------------------------------
function playFrom(e, t, board = false) {
  // Play the answer from time `t` seconds in. `board`: it plays the board in front, so the stage follows again.
  e = view.entries.find(x => x.id === e.id) || e;
  if (!playable(e) || (e.speech !== "ready" && t > 0)) return;   // a stream plays from its start: it is sought in once whole
  readerPlays(e);
  if (board) followAgain(false);   // the board in front is the one wanted: the stage keeps it (the answer's own cue fronts it)
  load(e, false); audio.currentTime = t;
  audio.playbackRate = speed; takeVoice(); audio.play().catch(playFailed);
}
function wordAt(e, t) {
  // The last word that has started by time t, or -1.
  let lo = 0, hi = e.words.length - 1, k = -1;
  while (lo <= hi) { const m = (lo + hi) >> 1; if (e.words[m][2] <= t) { k = m; lo = m + 1; } else hi = m - 1; }
  return k;
}
// The length of what plays, in seconds: 0 while an answer still streams (its audio has no length yet).
const lengthNow = () => Number.isFinite(audio.duration) ? audio.duration : 0;
function skip(by) { wholeSrc(); audio.currentTime = Math.min(Math.max(0, audio.currentTime + by), lengthNow() || audio.currentTime + Math.max(0, by)); paintPill(); }
// Play plays the answer the card shows. Only when the reader pinned the stage by hand (following off) does Play
// play the board in front instead: when the voice is not on that board (it came from an earlier answer, or this
// answer has moved past it), Play plays the board's explanation, from the sentence it came in with, and the board
// unfolds again, and the Play button says "Play answer N" in a word. A board no answer explains (a page, the key
// points) leaves Play as it is.
function boardStart() {
  if (!frontBoard || (!audio.paused && !audio.ended)) return null;
  const n = boardAnswer.get(frontBoard);
  const e = n ? view.entries.find(x => x.who === "claude" && x.n === n) : null;
  if (!e || e.speech !== "ready" || !e.words || !e.words.length) return null;
  const cue = (e.cues || []).find(c => c.view === frontBoard);
  if (!cue) return null;
  const onIt = current && current.id === e.id && !audio.ended && stateAt(e, wordCharAt(e, audio.currentTime)).front === frontBoard;
  if (onIt) return null;
  const w = e.words.find(w => w[0] >= cue.at) || e.words[e.words.length - 1];
  return {e, t: cue.at === 0 ? 0 : w[2]};
}
function wordCharAt(e, t) { const k = wordAt(e, t); return k < 0 ? -1 : e.words[k][0]; }
function togglePlay() {
  release();
  if (stopped && audio.paused) { if (stopped.stop.type === "deeper" || stopped.stop.type === "check") pickStop(0); else goOn(); return; }
  const b = follow ? null : boardStart();
  if (b) { playFrom(b.e, b.t, true); return; }
  if (!current) { const e = lastAnswer(); if (e) { readerPlays(e); takeVoice(); load(e, true); } return; }
  if (audio.paused) { readerPlays(current); takeVoice(); wholeSrc(); audio.play().catch(playFailed); } else audio.pause();
}
// ---- the keyboard: Space pauses and plays, ← and → move by a sentence ------------------
// An answer's sentence starts, in seconds: its first word and every word after one that ends a sentence.
function sentenceTimes(e) {
  if (!e.words || !e.words.length) return null;
  return sentenceRuns(e).map(([f]) => e.words[f][2]);
}
const AGAIN_S = 1.0;   // ← this soon after a sentence starts goes to the one before, as a player's previous track does
const SKIP_S = 5;      // an answer with no word timings moves by this much instead
function jump(dir) {
  if (!current) return;
  wholeSrc();
  const e = view.entries.find(x => x.id === current.id) || current, t = audio.currentTime || 0;
  const starts = sentenceTimes(e);
  if (!starts) { skip(dir * SKIP_S); return; }
  let to;
  if (dir < 0) {
    const i = starts.findLastIndex(s => s <= t + 0.05);
    to = i < 0 ? 0 : i > 0 && t - starts[i] < AGAIN_S * (audio.playbackRate || 1) ? starts[i - 1] : starts[i];
  } else to = starts.find(s => s > t + 0.05) ?? (lengthNow() || t);
  cueSync = true;
  audio.currentTime = to; paintPill();
  if (audio.paused) highlight();
}
