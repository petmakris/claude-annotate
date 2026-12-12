// Hands-free: one switch for one call. While it is on the page listens again after each answer, keeps the screen awake and can
// cover itself with a dark screen that says the state. It is the page's live mode (Send on pause, cut-in, the headset button) with
// four things set for this call only: the turn ends on a pause, answers play by themselves, the tab need not be in front, and a
// screen wake lock is held. Nothing is stored: a reload, End call, the end of the microphone or the switch itself turns it off, and
// the user's own settings come back as they were.
//
//   hfOn()            the switch on: the call (if the page has none yet), the microphone, the wake lock, the cover
//   hfEnd()           the switch off: every setting it held comes back, the lock is released, the cover goes
//   hfLiveStopped()   live mode ended by itself (asleep after ten quiet minutes, microphone lost): hands-free ends with it
//   paintHf()         the switch, the cover and its words; paintHfRing() the pause counting down on the cover
//   hfSetMode(mode)   "only_me" (this page's microphone) or "meeting" (the Mac's ears, no cover; call-meeting.js shows the room)
//   hfTell(on, mode)  POST /api/handsfree: the server knows the mode (its front desk, its ears); hfSend() POST /api/held/send

let hf = null;              // {was, liveWas, lock, lockWhy, mode, told, seenOn}: the settings it replaced, whether live mode was already on, how it listens
let hfMoving = false;       // the microphone is only moving to another input (call-live.js pickMic): hands-free stays on
let hfCoverOn = store.get("hfCover", false) === true;   // the dark cover while hands-free is on (Settings > Listening); off unless switched on: the green line is the default (12 December 2026)

// ---- on and off -----------------------------------------------------------------------------------------------------------
async function hfOn() {
  if (hf || CFG.readonly || view.ended) return;
  try { await ensureCall(); } catch (err) { if (err.needsAccount) callTrouble(err, hfOn); else setTrouble(t("act.nocall", {why: err.message}), t("trouble.again"), hfOn); return; }   // the page with no call: the switch makes it, as the first mic press does
  if (hf || view.ended) return;
  const h = hf = {was: {endMode, talkMode, autoplay, focusOnly}, liveWas: !!live, lock: null, lockWhy: "", mode: "only_me", told: false, seenOn: false, switching: false};   // it always starts as Only me: Meeting is a second press
  endMode = "send"; talkMode = "live"; autoplay = true; focusOnly = false;
  paintFocusOnly(); checkFocus();
  const ok = await startLive();
  if (hf !== h) {   // switched off while the microphone was being asked for: the one that opened for it closes
    if (ok && !hf && !h.liveWas) stopLive();
    return;
  }
  if (!ok) {
    const why = trouble ? trouble.text : "";
    hfEnd();
    setTrouble(t("hf.nomic", {why}), t("trouble.again"), hfOn);
    return;
  }
  announce(t("hf.announce.on"));
  hfTell(true, "only_me").then(r => { if (hf === h && r.ok) h.told = true; });   // an older server that has no such route changes nothing
  paintAll();
  hfLockOn();
}
// ---- how it listens: Only me or Meeting -----------------------------------------------------------------------------------
async function hfTell(on, mode) {
  try {
    const r = await api("/api/handsfree", {method: "POST", body: JSON.stringify({on, mode}), headers: {"Content-Type": "application/json"}});
    if (r.ok) return {ok: true};
    const b = await r.json().catch(() => ({}));
    return {ok: false, status: r.status, why: b.error || b.reason || b.why || t("send.http", {code: r.status})};
  } catch (err) { return {ok: false, status: 0, why: err.message}; }
}
// Meeting: the Mac's ears hear the room, so this page's microphone closes and the cover goes. Only me: the other way round. The
// server is told first; a refusal (the ears are another call's, no grant) leaves everything as it was and says why, with Try again.
async function hfSetMode(mode) {
  const h = hf; if (!h || h.mode === mode || h.switching) return;
  h.switching = true;
  const r = await hfTell(true, mode);
  if (hf !== h) return;
  h.switching = false;
  if (!r.ok && (mode === "meeting" || r.status === 409 || r.status === 503)) {
    setTrouble(t("hf.nomeeting", {why: r.why}), t("trouble.again"), () => hfSetMode(mode));
    paintAll();
    return;
  }
  h.mode = mode; h.told = r.ok; h.seenOn = false;
  if (mode === "meeting") {
    endMode = h.was.endMode; talkMode = h.was.talkMode;   // no microphone of this page is wanted: its own settings are back
    if (live) { hfMoving = true; stopLive(); hfMoving = false; }
    announce(t("hf.announce.meeting"));
  } else {
    endMode = "send"; talkMode = "live";
    hfMoving = true; const ok = await startLive(); hfMoving = false;
    if (hf !== h) return;
    if (!ok) { const why = trouble ? trouble.text : ""; hfEnd(); setTrouble(t("hf.nomic", {why}), t("trouble.again"), hfOn); return; }
    announce(t("hf.announce.on"));
  }
  paintFocusOnly(); checkFocus(); paintAll();
}
for (const b of document.querySelectorAll("#hfmodes button")) b.onclick = () => hfSetMode(b.dataset.mode);
$("hfsend").onclick = () => hfSend();
// What the server held back (state `held`): the newest, sent after all.
async function hfSend() {
  const item = hfHeldNewest(); if (!item) return;
  $("hfsend").disabled = true;
  try {
    const r = await api("/api/held/send", {method: "POST", body: JSON.stringify({id: item.id}), headers: {"Content-Type": "application/json"}});
    if (!r.ok) { const b = await r.json().catch(() => ({})); noteSend(t("hf.sendfail", {why: b.error || t("send.http", {code: r.status})}), "warn"); }
    else { view.v = -1; if (wake) wake(); }
  } catch (err) { noteSend(t("hf.sendfail", {why: err.message}), "warn"); }
  $("hfsend").disabled = false;
}
function hfHeldNewest() {
  const list = Array.isArray(view.held) ? view.held.filter(x => x && x.text) : [];
  return list.reduce((a, x) => !a || (x.at || 0) >= (a.at || 0) ? x : a, null);
}
function hfEnd(why = "") {
  const h = hf; if (!h) return;
  hf = null;
  if (h.told || h.mode === "meeting") hfTell(false, h.mode);   // the server lets go of the ears and the front desk
  endMode = h.was.endMode; talkMode = h.was.talkMode; autoplay = h.was.autoplay; focusOnly = h.was.focusOnly;
  hfRelease(h);
  leaveStop();   // and the button is not left filled for the next time
  if (live && !(h.liveWas && talkMode === "live")) stopLive();   // a microphone hands-free opened closes with it; one that was already open stays
  paintFocusOnly(); checkFocus();
  if (why) noteSend(t("hf.ended", {why}), "warn"); else announce(t("hf.announce.off"));
  paintAll();
}
// call-live.js stopLive(): live mode ended. Not when it is only moving to the input the user picked.
function hfLiveStopped(note) { if (hf && !hfMoving) hfEnd(note || ""); }
let keepSheet = false;   // the switch just pressed on: the sheet stays open, so the way it listens can be picked
$("handsfree").onclick = () => { keepSheet = !hf; if (hf) hfEnd(); else hfOn(); };

// ---- the wake lock --------------------------------------------------------------------------------------------------------
// The browser lets a page hold the screen awake and drops it when the tab is hidden: it is asked for again on each return.
async function hfLockOn() {
  const h = hf; if (!h || h.lock) return;
  if (!navigator.wakeLock || !navigator.wakeLock.request) { h.lockWhy = "unsupported"; paintHf(); return; }
  try {
    const sentinel = await navigator.wakeLock.request("screen");
    if (hf !== h || h.lock) { sentinel.release().catch(() => {}); return; }
    h.lock = sentinel; h.lockWhy = "";
    sentinel.addEventListener("release", () => { if (h.lock !== sentinel) return;
      h.lock = null;
      if (document.visibilityState === "visible") h.lockWhy = "released";   // the system took it back (a low battery): the cover stops saying the screen stays on
      paintHf();
    });
  } catch (err) { h.lockWhy = (err && err.name) || "refused"; }
  paintHf();
}
function hfRelease(h) { const s = h.lock; h.lock = null; if (s) s.release().catch(() => {}); }
document.addEventListener("visibilitychange", () => { if (hf && document.visibilityState === "visible" && !hf.lock) hfLockOn(); });
window.addEventListener("pagehide", () => { if (hf) hfRelease(hf); });

// ---- leaving: a press held, never a tap -----------------------------------------------------------------------------------
// The cover is for a phone in a mount or on a desk: a stray touch must not end it. The button fills while it is held and the
// switch goes off when it is full. Escape (a keyboard has no stray touches) leaves at once.
const LEAVE_MS = 800;
let leaveTimer = 0;
function leaveStart(ev) {
  if (leaveTimer || (ev && ev.repeat)) return;
  $("hfleave").classList.add("holding");
  leaveTimer = setTimeout(() => { leaveTimer = 0; hfEnd(); }, LEAVE_MS);
}
function leaveStop() { clearTimeout(leaveTimer); leaveTimer = 0; $("hfleave").classList.remove("holding"); }
$("hfleave").addEventListener("pointerdown", leaveStart);
for (const name of ["pointerup", "pointerleave", "pointercancel", "blur"]) $("hfleave").addEventListener(name, leaveStop);
$("hfleave").addEventListener("keydown", ev => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); leaveStart(ev); } });
$("hfleave").addEventListener("keyup", ev => { if (ev.key === "Enter" || ev.key === " ") leaveStop(); });
document.addEventListener("keydown", ev => { if (ev.key === "Escape" && hf && !$("hfcover").hidden) { ev.preventDefault(); hfEnd(); } });

$("hfcoverrow").onclick = () => { hfCoverOn = !hfCoverOn; store.set("hfCover", hfCoverOn); paintHf(); };

// ---- what the cover says --------------------------------------------------------------------------------------------------
function hfState() {
  if (!live || live.muted || live.parked || live.suspended) return "paused";   // a microphone that hears nothing still listens: the warning line says so
  if (live.speech) return "hearing";
  if (current && !audio.paused) return "speaking";
  if (busy || waitActive()) return "thinking";
  return "listening";
}
const HF_WORDS_MAX = 240;
// The words in large type say what the state is about. Hearing you: the words heard so far, none until there are some. Thinking:
// the question being worked on, only while it is the newest thing in the call. Never the answer before: it is not what is being
// heard or worked on. Speaking, Listening and Paused: the newest question or answer of the call.
function hfWords(state) {
  const newest = view.entries.filter(x => (x.who === "you" || x.who === "claude") && !x.withdrawn).pop();
  let words = "";
  if (state === "hearing") words = $("heardnow").hidden ? "" : $("heardnow").textContent;
  else if (state === "thinking") words = newest && newest.who === "you" ? newest.text : "";
  else words = newest ? newest.text : "";
  words = String(words || "").replace(/\s+/g, " ").trim();
  return words.length > HF_WORDS_MAX ? words.slice(0, HF_WORDS_MAX).trimEnd() + "…" : words;
}

// Speaking: the sentence being said, in large type, its words lit as the voice says them, as the conversation lights them
// (highlight() in call-shell.js calls hfLight with the word being said). hfSpoken holds the sentence on the cover.
let hfSpoken = null;   // {id, from, to, spans: [[word index, span]]}
function hfSentenceOf(e, k) {
  const at = k >= 0 ? e.words[k][0] : 0, starts = [0, ...(e.starts || [])];
  let from = 0;
  for (const x of starts) if (x <= at) from = x;
  const next = starts.find(x => x > from);
  return [from, next === undefined ? e.text.length : next];
}
function hfSpeakingWords(e, k) {
  const [from, to] = hfSentenceOf(e, k), box = document.createElement("span"), spans = [];
  box.className = "hf-said";
  let pos = from;
  e.words.forEach((w, i) => {
    if (w[0] < from || w[0] >= to) return;
    if (w[0] > pos) box.append(e.text.slice(pos, w[0]));
    const span = document.createElement("span"); span.className = "w"; span.textContent = e.text.slice(w[0], w[1]);
    box.append(span); spans.push([i, span]); pos = w[1];
  });
  const tail = e.text.slice(pos, to).trimEnd(); if (tail) box.append(tail);
  hfSpoken = {id: e.id, from, to, spans};
  return box;
}
function hfLight(k) {
  if (!hf || $("hfcover").hidden || !current) return;
  const h = hfSpoken;
  if (!h || h.id !== current.id || (k >= 0 && (current.words[k][0] < h.from || current.words[k][0] >= h.to))) { paintHf(); return; }
  for (const [i, span] of h.spans) { span.classList.toggle("said", i < k); span.classList.toggle("now-word", i === k); }
}

let hfSig = "";
function paintHf() {
  if (hf && view.ended) { hfEnd(); return; }
  const on = !!hf, sw = $("handsfree");
  sw.hidden = !!CFG.readonly || !!view.ended;
  sw.setAttribute("aria-checked", String(on));
  $("app").toggleAttribute("data-handsfree", on || (meetingRunning() && !view.ended));
  $("hfcoverrow").setAttribute("aria-pressed", String(hfCoverOn));
  // An answer being said, or Claude at work, is not quiet: the ten quiet minutes (call-live.js) count from the last of them.
  if (on && live && (waitActive() || (current && !audio.paused))) live.lastVoice = performance.now();
  const cover = on && hfCoverOn && hf.mode !== "meeting" && openPop !== "pTools", el   // the sheet that picks the mode is not hidden under it
  = $("hfcover");   // a meeting has no dark cover, whatever the setting
  paintHfMode();
  if (el.hidden === cover) el.hidden = !cover;
  // The phone's Back on the cover leaves hands-free, as Escape does, instead of leaving the page (which would end it anyway).
  if (cover) backOpen("handsfree", () => { if (hf) hfEnd(); }); else backShut("handsfree");
  if (!cover) { hfSig = ""; return; }
  const state = hfState(), why = hf.lockWhy ? t("hf.nolock") : t("hf.awake");
  const timed = state === "speaking" && current && current.words && current.words.length ? current : null;
  const k = timed ? wordAt(timed, audio.currentTime) : -1, span = timed ? hfSentenceOf(timed, k) : null;
  const words = timed ? "said:" + timed.id + ":" + span.join("-") + ":" + timed.words.length : hfWords(state);
  // The line above the field is under the cover: what it warns of (a trouble and its button, the microphone held back) is said here too.
  const n = noteText(), warn = n && n.warn ? n : null;
  const held = hfHeldNewest();
  const sig = [uiLang, state, words, why, warn ? warn.text + "|" + (warn.fix ? warn.fix.label : "") : "", held ? held.id + ":" + held.text : ""].join("§");
  if (sig === hfSig) { paintHfRing(); return; }
  hfSig = sig;
  el.dataset.state = state;
  $("hfstate").textContent = t("hf.s." + state);
  hfSpoken = null;
  if (timed) { $("hfwords").replaceChildren(hfSpeakingWords(timed, k)); hfLight(k); }
  else $("hfwords").textContent = words || (state === "listening" || state === "paused" ? t("hf.nowords") : "");   // "Say what you need" only when it is the user's turn
  $("hfwords").classList.toggle("empty", !words);
  $("hfawake").textContent = why; $("hfawake").classList.toggle("warn", !!hf.lockWhy);
  $("hfheld").hidden = !held; $("hfheldt").textContent = held ? "“" + held.text + "”" : "";
  $("hfwarn").hidden = !warn; $("hfwarnt").textContent = warn ? warn.text : "";
  const fix = $("hfwarnfix"); fix.hidden = !(warn && warn.fix); fix.textContent = warn && warn.fix ? warn.fix.label : "";
  fix.onclick = warn && warn.fix ? () => { if (trouble && trouble.run === warn.fix.run) trouble = null; paintAll(); warn.fix.run(); } : null;
  paintHfRing();
}
// The way it listens, in the tools sheet under the switch: two toggle buttons and one line, while it is on.
function paintHfMode() {
  const on = !!hf && !view.ended && !CFG.readonly;
  $("hfsub").hidden = !on;
  if (!on) return;
  for (const b of $("hfmodes").children) b.setAttribute("aria-pressed", String(b.dataset.mode === hf.mode));
  const cap = t("hf.cap." + hf.mode); if ($("hfcap").textContent !== cap) $("hfcap").textContent = cap;
}
// The pause before a turn is sent, counting down on the cover as it does on the field.
let hfRingShown = null;
function paintHfRing() {
  if (!hf || $("hfcover").hidden) return;
  const left = typeof ringLeftMs === "function" ? ringLeftMs() : null, el = $("hfring");
  if (el.hidden !== (left === null)) el.hidden = left === null;
  if (left === null) { hfRingShown = null; return; }
  $("hfringp").style.strokeDashoffset = String(Math.round(100 * (1 - left / (endDelay * 1000))));
  const n = Math.ceil(left / 1000);
  if (n !== hfRingShown) { hfRingShown = n; $("hfringn").textContent = n; }
}
