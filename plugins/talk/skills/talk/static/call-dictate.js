// A note made from this page (D): the page before any call, dictating into the message field, the three actions on the words in
// it, and a past note read without a call. Nothing here starts by itself: the first press of the microphone, or Send, makes the call
// (ensureCall), and a note is read once when its page opens.
//
//   ensureCall()      the first press: POST /api/start, then this page is that call's page (address, token, poll)
//   startPage()       what the page does when it opens: poll a call, wait for a press on a page with no call, read a past note
//   heardLive()       the words heard while the user speaks, written into the field (never into a bubble)
//   restoreField()    the field as it stood before a recording that was given up on
//   fieldChanged()    the words in the field are kept with the note (debounced), so words never sent are not lost
//   paintActs()       Copy, Refine and Send under the field while it holds words
//   emit()            the events a button raises for whatever answers it: talk:send, talk:refine (cancelable) and talk:copy

// ---- the events ---------------------------------------------------------------------------------------------------
// A listener that handles the event sets detail.handled = true (and, for talk:send, may cancel it to send the turn itself).
function emit(name, detail, cancelable = false) {
  if (typeof CustomEvent !== "function" || typeof document.dispatchEvent !== "function") return true;
  detail.call = CFG.call;   // the caller's own object goes out, so what a listener sets on it (handled) comes back
  const ev = new CustomEvent(name, {cancelable, detail});
  try { document.dispatchEvent(ev); } catch (err) { console.error(err); return true; }   // a listener that throws never stops a send
  return !ev.defaultPrevented;
}

// ---- the first press makes the call -------------------------------------------------------------------------------
let callMaking = null;
function ensureCall() {
  if (CFG.token) return Promise.resolve();
  if (callMaking) return callMaking;
  callMaking = (async () => {
    const r = await fetch("/api/start", {method: "POST", headers: {"Content-Type": "application/json", "X-Talk-Page": "1"},
      body: JSON.stringify({language: CFG.language && CFG.language !== "auto" ? CFG.language : language, voice: voice || null})});
    const b = await r.json().catch(() => ({}));
    if (!r.ok || !b.token) throw new Error(b.error || t("http", {code: r.status}));
    CFG.call = b.call; CFG.token = b.token; CFG.topic = b.topic || CFG.topic; if (b.voice) { CFG.voice = b.voice; voice = b.voice; }
    $("topic").textContent = CFG.topic; $("topic").title = CFG.topic; document.title = "Talk · " + CFG.topic;
    try { history.replaceState(null, "", b.path); } catch {}   // a reload is now this call's page
    $("app").removeAttribute("data-idle");
    startPoll();
    fieldSaved = null; fieldChanged();   // the words already in the field are the note's first
    paintAll();
  })();
  callMaking.catch(() => { callMaking = null; });   // a refused start can be pressed again
  return callMaking;
}

let polling = false;
function startPoll() { if (polling) return; polling = true; claimPlayer(false); poll(); }

// ---- the page opens -----------------------------------------------------------------------------------------------
function startPage() {
  $("app").toggleAttribute("data-dictate", DICTATE);
  $("app").toggleAttribute("data-idle", IDLE && !CFG.token);
  $("app").toggleAttribute("data-readonly", !!CFG.readonly);
  if (CFG.readonly) { readNote(); return; }
  if (CFG.token) startPoll();
  // With no call the page is whole and quiet: no poll, no claim, no floor. The field and the microphone are ready.
}

// ---- the words in the field ---------------------------------------------------------------------------------------
// While a recording runs the words heard so far are the field's words after what stood there before. The field is read-only
// then, so a key never fights the engine; when the recording ends the words heard replace them (writeOut with the base).
function heardLive(words, r) {
  if (!DICTATE) { showHeard(words); return; }
  const base = (r.base || "").trimEnd(), heard = String(words || "").trim();
  const t = $("text"); t.value = base && heard ? base + " " + heard : base || heard;
  fitText(); t.scrollTop = t.scrollHeight;
}
function restoreField(base) { const t = $("text"); t.value = base || ""; fitText(); }

let fieldSaved = null, fieldTimer = 0;
const FIELD_SAVE_MS = 700;
function fieldChanged() {
  if (!CFG.token || CFG.readonly) return;
  clearTimeout(fieldTimer); fieldTimer = setTimeout(saveField, FIELD_SAVE_MS);
}
async function saveField(keep = false) {
  clearTimeout(fieldTimer);
  if (!CFG.token || CFG.readonly) return;
  const text = $("text").value;
  if (text === fieldSaved || (fieldSaved === null && !text)) return;
  fieldSaved = text;
  try {
    await api("/api/field", {method: "POST", keepalive: keep, headers: {"Content-Type": "application/json"}, body: JSON.stringify({text})});
  } catch { fieldSaved = null; }   // not saved: the next change tries again
}
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") saveField(true); });
window.addEventListener("pagehide", () => saveField(true));

// A page opened on a call (a reload, a restart) gets the words it left in the field back, once, when the field is empty.
let fieldRestored = false;
function dictateOnView(before) {
  if (fieldRestored) return;
  fieldRestored = true;
  const kept = typeof view.field === "string" ? view.field : "";
  const t = $("text");
  if (kept && !t.value && !view.ended) { t.value = kept; fieldSaved = kept; fitText(); }
  else fieldSaved = kept || null;
}

// ---- Copy, Refine, Send -------------------------------------------------------------------------------------------
const actsOn = () => !CFG.readonly && !view.ended && !recorder && !!$("text").value.trim();
function paintActs() {
  const on = actsOn(), el = $("acts");
  if (el.hidden === !on) return;
  el.hidden = !on;
}
async function copyWords(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch {}
  const ta = document.createElement("textarea"); ta.value = text; ta.style.cssText = "position:fixed;opacity:0";
  document.body.append(ta); ta.select();
  let ok = false; try { ok = document.execCommand("copy"); } catch {}
  ta.remove(); return ok;
}
async function actCopy() {
  const text = $("text").value.trim(); if (!text) return;
  try { await ensureCall(); } catch (err) { showError(t("act.nocall", {why: err.message})); return; }   // the words are kept with a note
  await saveField();
  emit("talk:copy", {text});
  if (await copyWords(text)) noteSend(t("act.copied")); else noteSend(t("act.copyfail"), "warn");
}
async function actRefine() {
  const text = $("text").value.trim(); if (!text) return;
  try { await ensureCall(); } catch (err) { showError(t("act.nocall", {why: err.message})); return; }
  await saveField();
  const detail = {text, handled: false};
  emit("talk:refine", detail);   // whatever answers a Refine takes the words from the event and sets handled
  if (!detail.handled) noteSend(t("act.refine.none"), "warn");
}
$("actcopy").onclick = actCopy;
$("actrefine").onclick = actRefine;
$("actsend").onclick = () => sendText();

// ---- a past note --------------------------------------------------------------------------------------------------
// The conversation of a note that ended, drawn by the page's own conversation code from the note's record, with its three
// copies where the field was. There is no call behind it: nothing is polled, claimed or sent.
let pastNote = null;
async function readNote() {
  const id = CFG.note && CFG.note.id;
  try {
    const r = await fetch("/api/notes/" + encodeURIComponent(id), {cache: "no-store"});
    const b = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(b.error || t("http", {code: r.status}));
    pastNote = b;
  } catch (err) { showError(t("note.loadfail", {why: err.message})); return; }
  let n = 0; const entries = pastNote.entries.map(e => e.who === "claude" ? {...e, n: ++n, speech: "skipped"} : e);
  view = {v: 1, entries, working: false, stalled: false, listening: false, activity: [], turn: {entries: [], earlier: 0},
          ended: pastNote.note.ended || "closed", heard_upto: 1e9, acks: [], calls: []};
  seen = new Set(entries.filter(e => e.who === "claude").map(e => e.id));
  paintAll(); paintNoteBar();
}
function noteCopy(what) {
  const text = what === "text" ? pastNote.text : what === "prompt" ? pastNote.prompt : pastNote.note.attach;
  if (!text) return;
  copyWords(text).then(ok => noteSend(t(ok ? "act.copied" : "act.copyfail"), ok ? "" : "warn"));
}
function paintNoteBar() {
  if (!pastNote) return;
  const row = {text: ["notecopytext", !!pastNote.text.trim(), "note.notext"], prompt: ["notecopyprompt", !!pastNote.prompt.trim(), "note.noprompt"],
               attach: ["notecopyattach", !!pastNote.note.attach, "note.noattach"]};
  for (const [what, [id, ok, why]] of Object.entries(row)) {
    const b = $(id); b.disabled = !ok; b.title = ok ? "" : t(why);
    b.onclick = () => noteCopy(what);
  }
}
