// Hands-free (H): one switch for one call. While it is on the page listens again after each answer, keeps the screen awake and can
// cover itself with a dark screen that says the state. It is the page's live mode (Send on pause, cut-in, the headset button) with
// four things set for this call only: the turn ends on a pause, answers play by themselves, the tab need not be in front, and a
// screen wake lock is held. Nothing is stored: a reload, End call, the end of the microphone or the switch itself turns it off, and
// the user's own settings come back as they were.
//
//   hfOn()            the switch on: the call (if the page has none yet), the microphone, the wake lock, the cover
//   hfEnd()           the switch off: every setting it held comes back, the lock is released, the cover goes
//   hfLiveStopped()   live mode ended by itself (asleep after ten quiet minutes, microphone lost): hands-free ends with it
//   paintHf()         the switch, the cover and its words; paintHfRing() the pause counting down on the cover

let hf = null;              // {was, liveWas, lock, lockWhy}: the settings it replaced, and whether live mode was already on
let hfMoving = false;       // the microphone is only moving to another input (call-live.js pickMic): hands-free stays on
let hfCoverOn = store.get("hfCover", true) !== false;   // the dark cover while hands-free is on (Settings > Listening)

// ---- on and off -----------------------------------------------------------------------------------------------------------
async function hfOn() {
  if (hf || CFG.readonly || view.ended) return;
  try { await ensureCall(); } catch (err) { setTrouble(t("act.nocall", {why: err.message}), t("trouble.again"), hfOn); return; }   // the page with no call: the switch makes it, as the first mic press does
  if (hf || view.ended) return;
  const h = hf = {was: {endMode, talkMode, autoplay, focusOnly}, liveWas: !!live, lock: null, lockWhy: ""};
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
  paintAll();
  hfLockOn();
}
function hfEnd(why = "") {
  const h = hf; if (!h) return;
  hf = null;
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
$("handsfree").onclick = () => { if (hf) hfEnd(); else hfOn(); };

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
  $("app").toggleAttribute("data-handsfree", on);
  $("hfcoverrow").setAttribute("aria-pressed", String(hfCoverOn));
  // An answer being said, or Claude at work, is not quiet: the ten quiet minutes (call-live.js) count from the last of them.
  if (on && live && (waitActive() || (current && !audio.paused))) live.lastVoice = performance.now();
  const cover = on && hfCoverOn, el = $("hfcover");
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
  const sig = [uiLang, state, words, why, warn ? warn.text + "|" + (warn.fix ? warn.fix.label : "") : ""].join("§");
  if (sig === hfSig) { paintHfRing(); return; }
  hfSig = sig;
  el.dataset.state = state;
  $("hfstate").textContent = t("hf.s." + state);
  hfSpoken = null;
  if (timed) { $("hfwords").replaceChildren(hfSpeakingWords(timed, k)); hfLight(k); }
  else $("hfwords").textContent = words || (state === "listening" || state === "paused" ? t("hf.nowords") : "");   // "Say what you need" only when it is the user's turn
  $("hfwords").classList.toggle("empty", !words);
  $("hfawake").textContent = why; $("hfawake").classList.toggle("warn", !!hf.lockWhy);
  $("hfwarn").hidden = !warn; $("hfwarnt").textContent = warn ? warn.text : "";
  const fix = $("hfwarnfix"); fix.hidden = !(warn && warn.fix); fix.textContent = warn && warn.fix ? warn.fix.label : "";
  fix.onclick = warn && warn.fix ? () => { if (trouble && trouble.run === warn.fix.run) trouble = null; paintAll(); warn.fix.run(); } : null;
  paintHfRing();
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
