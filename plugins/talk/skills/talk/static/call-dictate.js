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
// The call could not be made (the speech engine would not start, the server said no): the line above the field says why, with the
// button that tries the same thing again. Never a toast that only says an HTTP status.
function callTrouble(err, retry) { setTrouble(t("act.nocall", {why: err.message}), t("trouble.again"), retry); trouble.call = true; }

let callMaking = null;
function ensureCall() {
  if (CFG.token) return Promise.resolve();
  if (callMaking) return callMaking;
  callMaking = (async () => {
    const r = await fetch("/api/start", {method: "POST", headers: {"Content-Type": "application/json", "X-Talk-Page": "1"},
      body: JSON.stringify({language: CFG.language && CFG.language !== "auto" ? CFG.language : language, voice: voice || null,
                            page: PAGE_ID, stage: stageRoom(),   // this page's width: whether a stage fits (the server tells Claude)
                            ...(pickedPersona ? {persona: pickedPersona} : {})})});
    const b = await r.json().catch(() => ({}));
    if (!r.ok || !b.token) throw new Error(b.error || t("http", {code: r.status}));
    floorN = b.floor_n || 0;   // the note holds the floor from the start: its first poll must not read an older call's as a take
    if (b.persona) CFG.personaOf = {...b.persona, placeholder: ((CFG.personas || []).find(p => p.id === b.persona.id) || {}).placeholder || ""};
    clearDraft();   // the words are this call's from here: kept for the page with no call, the next new note would open with them
    CFG.call = b.call; CFG.token = b.token; CFG.topic = b.topic || CFG.topic; if (b.voice) { CFG.voice = b.voice; voice = b.voice; }
    $("topic").textContent = CFG.topic; $("topic").title = CFG.topic; document.title = tabName(CFG.topic);
    try { history.replaceState(history.state, "", b.path); } catch {}   // a reload is now this call's page; a layer's step stays its own
    CFG.path = b.path;   // a Back that closes a layer opened before the note returns to a step without it: popstate puts it back
    $("app").removeAttribute("data-idle");
    startPoll();
    if (trouble && trouble.call) clearTrouble();   // the call that could not be made is made now
    saveDraft();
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
  startWho();
  // A past note takes no words, read or not: ended from the start, or its field would show and a Send in it would make a new note.
  if (CFG.readonly) { view = {...view, ended: "closed"}; paintAll(); readNote(); return; }
  if (CFG.token) startPoll();
  // With no call the page is whole and quiet: no poll, no claim, no floor. The field and the microphone are ready.
}

// ---- the words in the field ---------------------------------------------------------------------------------------
// While a recording runs the words heard so far are the field's words after what stood there before. The field is read-only
// then, so a key never fights the engine; when the recording ends the words heard replace them (writeOut with the base).
function heardLive(words, r) {
  if (!DICTATE || r.base === undefined) { showHeard(words); return; }   // an utterance of hands-free is sent, never written into the field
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
  if (view.stage_url && !CFG.stageUrl) adoptStage(view.stage_url);
  if (fieldRestored) return;
  fieldRestored = true;
  const kept = typeof view.field === "string" ? view.field : "";
  const t = $("text");
  if (kept && !t.value && !view.ended) { t.value = kept; fieldSaved = kept; fitText(); }
  else fieldSaved = kept || null;
}

// ---- who answers a new note ---------------------------------------------------------------------------------------
// With a persona set up, the page with no call shows a row of toggle buttons above the strip: Claude, then each persona. The choice
// is this page's only (pickedPersona in call-i18n.js): it goes with the first press (ensureCall) and is never stored, so a new page is
// always Claude's unless its address names a persona (/p/<id>). Once the note exists the row is gone and a chip beside the title says
// who answers. A persona whose service cannot answer now has its button off, and the line above says why.
const whoCards = () => (CFG.personas || []);
const whoChoosing = () => whoCards().length > 0 && !CFG.token && !CFG.readonly;
function startWho() {
  const first = whoCards().find(p => p.id === CFG.persona);
  if (first && first.available && !CFG.token) { pickedPersona = first.id; whoSig = ""; paintAll(); }   // the address chose it: shown, nothing started
  if (CFG.personaMissing && !CFG.token) noteSend(t("who.missing", {id: CFG.personaMissing}), "warn");
}
function pickPersona(id) {
  if (!whoChoosing()) return;
  const card = whoCards().find(p => p.id === id);
  if (id && !(card && card.available)) return;
  pickedPersona = id || "";
  whoSig = ""; paintAll();
}
let whoSig = "";
function paintWho() {
  const p = personaOf(), chip = $("pchip"), row = $("whoseg"), about = $("whoabout");
  if (!chip || !row || !about) return;
  chip.hidden = !p;
  if (p && chip.textContent !== p.name) { chip.textContent = p.name; chip.title = p.name; }
  const on = whoChoosing();
  const sig = on ? [uiLang, pickedPersona, whoCards().map(c => c.id + (c.available ? "+" : "-")).join(",")].join("§") : "";
  if (sig === whoSig && row.hidden === !on) return;
  whoSig = sig; row.hidden = !on;
  if (!on) { row.replaceChildren(); about.hidden = true; about.textContent = ""; return; }
  const button = (id, label, off) => {
    const b = document.createElement("button"); b.type = "button"; b.textContent = label; b.dataset.who = id;
    b.setAttribute("role", "radio"); b.setAttribute("aria-checked", String(pickedPersona === id));
    if (off) { b.setAttribute("aria-disabled", "true"); b.title = off; }
    b.onclick = () => pickPersona(id);
    return b;
  };
  row.replaceChildren(button("", t("who.claude")), ...whoCards().map(c => button(c.id, c.name, c.available ? "" : c.why || " ")));
  const picked = whoCards().find(c => c.id === pickedPersona), down = whoCards().find(c => !c.available);
  // One quiet line under the row: what the persona is (the toggle already says who answers). What it has read is the tooltip.
  let line = "", tip = "";
  if (picked) {
    const clean = x => String(x || "").trim().replace(/[.;]+$/, "");
    line = clean(picked.about) || picked.name;
    tip = [clean(picked.about), clean(picked.holds)].filter(Boolean).join("; ");
  }
  else if (down) line = tip = t("who.down", {who: down.name, why: down.why || ""});
  about.hidden = !line; about.textContent = line; about.title = tip;
}
// A persona's sources under its answer: links, opened in a tab of their own and never read aloud. Only http and https links are drawn.
function buildSources(list) {
  const row = document.createElement("div"); row.className = "srcs"; row.setAttribute("role", "list"); row.setAttribute("aria-label", t("src.name"));
  for (const s of list) {
    if (s && s.kind === "meeting" && !s.url) {   // from the meeting itself: a chip with no link
      const chip = document.createElement("span"); chip.className = "chip"; chip.setAttribute("role", "listitem"); chip.textContent = s.title || t("mt.title");
      row.append(chip); continue;
    }
    if (!s || !/^https?:\/\//i.test(String(s.url || ""))) continue;
    const a = document.createElement("a"); a.href = s.url; a.target = "_blank"; a.rel = "noopener noreferrer"; a.setAttribute("role", "listitem");
    a.textContent = s.title || s.url;
    const what = [s.kind, s.detail].filter(Boolean).join(", ");
    if (what) { const k = document.createElement("small"); k.textContent = what; a.append(k); }
    row.append(a);
  }
  return row;
}
function buildKept(s) {
  const p = document.createElement("p"); p.className = "kept"; const who = personaOf();
  p.textContent = t("kept", {who: who ? who.name : "", kind: s.kind || t("kept.item"), id: s.id});
  return p;
}

// ---- Copy, Refine, Send -------------------------------------------------------------------------------------------
// A dictated note's recording is being turned into words: the field shows them as heard so far, and the words heard replace it.
const heardComing = () => DICTATE && busy && endMode !== "send";
const actsOn = () => !heardComing() && !CFG.readonly && !view.ended && !recorder && !!$("text").value.trim();
function paintActs() {
  paintAttach(); paintAsk(); paintWho();
  $("actrefine").hidden = !!personaOf();   // Refine is Talk's own Claude run: a persona's note has none
  const on = actsOn(), el = $("acts");
  $("actcopy").hidden = !on;   // Copy is a row of the tools behind + (call-drawer.js)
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
  try { await ensureCall(); } catch (err) { callTrouble(err, actCopy); return; }   // the words are kept with a note
  await saveField();
  emit("talk:copy", {text});
  if (await copyWords(text)) noteSend(t("act.copied")); else noteSend(t("act.copyfail"), "warn");
}
async function actRefine() {
  const raw = $("text").value, text = raw.trim(); if (!text) return;
  try { await ensureCall(); } catch (err) { callTrouble(err, actRefine); return; }
  await saveField();
  const detail = {text, handled: false};
  emit("talk:refine", detail);   // whatever else answers a Refine takes the words from the event and sets handled
  if (detail.handled) return;
  // Otherwise Talk's own Claude run does: the words go as a turn marked refine, and the recipe is what Claude is given with them.
  if (await sendWords(text, {refine: true})) { clearSent(raw); fitText(); }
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
  } catch (err) { setTrouble(t("note.loadfail", {why: err.message}), t("trouble.again"), readNote); return; }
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

// ---- a turn sent by a press ----------------------------------------------------------------------------------------
// Refine and a press on a question card send words that are not in the field's own Send path: the field is cleared only when the
// turn went (Refine), and a card's press leaves whatever is typed in the field alone.
async function sendWords(text, extra = {}) {
  text = String(text || "").trim(); if (!text) return false;
  try { await ensureCall(); } catch (err) { callTrouble(err, () => sendWords(text, extra)); return false; }
  takeFloor(null);
  try {
    const resp = await api("/api/say", {method: "POST", body: JSON.stringify({text, ...extra}), headers: {"Content-Type": "application/json"}});
    const body = await resp.json().catch(() => ({}));
    if (!resp.ok) { showError(body.error || t("w.fail.http", {code: resp.status})); noteSend(t("w.notsent"), "warn"); return false; }
    clearNoteLine(); release(); if (!audio.paused) audio.pause(); view.v = -1;
    turnSent({via: "typed", text, entry: body.entry ? body.entry.id : null});
    if (wake) wake();
    return true;
  } catch (err) { showError(t("w.fail", {why: err.message})); noteSend(t("w.notsent"), "warn"); return false; }
}

// ---- the attach line -----------------------------------------------------------------------------------------------
// Once a Claude session answers this note, a button in the header copies the exact line that continues it in a terminal. It is
// used now and then, so it takes no room above the message field.
function paintAttach() {
  const line = (!CFG.readonly && view.attach) || "", btn = $("attachbtn");
  btn.hidden = !line;
  btn.dataset.line = line;
}
$("attachbtn").onclick = () => { const line = $("attachbtn").dataset.line; if (line) copyWords(line).then(ok => noteSend(t(ok ? "act.copiedattach" : "act.copyfail"), ok ? "" : "warn")); };

// ---- a question card -----------------------------------------------------------------------------------------------
// [[ask: question | choice | choice]] ends an answer with a card under it. A press is the reader's next turn, so the card is
// there only while that answer is the newest thing in the call. The same card asks which project folder Start work means.
let askSent = null;   // the answer whose card was pressed: its turn is sent, so a second tap before the next poll sends nothing
let startAsk = null, askBusy = false, askSig = "";
function askOf() {
  if (CFG.readonly || view.ended) return null;
  if (startAsk) return {question: startAsk.question, choices: startAsk.choices, start: true};
  const last = view.entries.filter(e => e.who === "you" || e.who === "claude").pop();
  return last && last.who === "claude" && last.ask && last.id !== askSent ? last.ask : null;
}
function paintAsk() {
  const ask = askOf(), card = $("askcard");
  const sig = ask ? [uiLang, ask.question, ask.choices.join("|"), askBusy].join("§") : "";
  if (sig === askSig) return;
  askSig = sig;
  card.hidden = !ask;
  if (!ask) { card.replaceChildren(); return; }
  const q = document.createElement("p"); q.className = "sq"; q.textContent = ask.question;
  const row = document.createElement("div"); row.className = "sbtns";
  for (const label of ask.choices) {
    const b = document.createElement("button"); b.type = "button"; b.className = "btn"; b.textContent = label; b.disabled = askBusy;
    b.onclick = () => pressAsk(ask, label);
    row.append(b);
  }
  card.replaceChildren(q, row);
}
async function pressAsk(ask, label) {
  if (askBusy) return;
  askBusy = true; paintAsk();
  try {
    if (ask.start) await startWork(label);
    else {
      const from = view.entries.filter(e => e.who === "you" || e.who === "claude").pop();
      if (await sendWords(label, {answering: ask.question}) && from) askSent = from.id;
    }
  } finally { askBusy = false; paintAsk(); }
}

// ---- a refined prompt ----------------------------------------------------------------------------------------------
// The prompt arrives as an answer that is not spoken: its words bare, with Copy and Start work under them.
function buildPromptActs(entry) {
  const row = document.createElement("div"); row.className = "pacts";
  const copy = document.createElement("button"); copy.type = "button"; copy.className = "act"; copy.textContent = t("act.promptcopy");
  copy.onclick = () => copyWords(entry.text).then(ok => noteSend(t(ok ? "act.copied" : "act.copyfail"), ok ? "" : "warn"));
  const go = document.createElement("button"); go.type = "button"; go.className = "act go"; go.textContent = t("act.startwork");
  go.onclick = () => startWork();
  if (CFG.readonly) { row.append(copy); return row; }   // a past note has no call to start work from; its prompt can still be copied
  row.append(copy, go);
  return row;
}
// Start work opens a new note in a project folder, with the prompt as its first turn. With no folder named the server answers with
// the folders to choose from, and the choice comes back here as the card's press.
let startBusy = false;   // a second tap must not start the work twice
window.addEventListener("pageshow", () => { startBusy = false; });   // back from the new note
async function startWork(folder) {
  if (startBusy) return;
  startBusy = true;
  let gone = false;
  try {
    const r = await api("/api/start-work", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(folder ? {folder} : {})});
    const b = await r.json().catch(() => ({}));
    if (!r.ok) { showError(t("act.startfail", {why: b.error || t("http", {code: r.status})})); startAsk = null; paintAsk(); return; }
    if (b.ask) { startAsk = b.ask; paintAsk(); return; }
    startAsk = null; paintAsk();
    noteSend(t("act.started", {folder: b.folder}));
    gone = true; location.assign(b.path);
  } catch (err) { showError(t("act.startfail", {why: err.message})); startAsk = null; paintAsk(); }
  finally { if (!gone) startBusy = false; }
}
