// ---- the floor: one call talks at a time ----------------------------------
// Pressing Talk, sending text or playing an answer takes the floor for this call. Every other call's
// page then pauses its voice and stops its recording, and this page does the same when another call
// takes it. Pages in this browser hear it at once on a BroadcastChannel; a page on another device
// hears it on its next poll. floorN is the count of floor changes this page has seen; floorEpoch
// counts the takes made here, so a poll that left before a take cannot undo it.
let floorN = 0, floorEpoch = 0, heardSent = null;
const floorChannel = "BroadcastChannel" in window ? new BroadcastChannel("talk-floor") : null;
let floorTakenAt = -Infinity;
const FLOOR_CROSS_MS = 2000;
function takeFloor(heard) {
  if (!CFG.token) return;   // the page with no call has no floor to take
  const epoch = ++floorEpoch;
  floorTakenAt = performance.now();
  floorNote = null;
  if (floorChannel) floorChannel.postMessage({call: CFG.call});
  api("/api/floor", {method: "POST", body: JSON.stringify(heard == null ? {} : {heard}), headers: {"Content-Type": "application/json"}})
    .then(r => r.ok ? r.json() : null).then(b => { if (b && epoch === floorEpoch) { floorN = b.floor_n; if (wake) wake(); } }).catch(() => {});
}
function topicOf(id) { const c = (view.calls || []).find(x => x.id === id); return c ? c.topic : ""; }
// Another call took the voice: this page paused, and says so in the line above the field (floorNote), never
// in a toast over the board. The words name the call, not what it did: the page cannot tell playing from talking.
let floorNote = null;       // {id, topic}: why this call is paused, until the voice is taken back here or the note is dismissed
function floorWords(note) { return t("floor.words", {who: note.topic ? "“" + note.topic + "”" : t("floor.another")}); }
function yieldFloor(id) {
  const busyHere = !audio.paused || !!recorder || listening();
  if (!audio.paused) audio.pause();
  if (recorder) sendRecording();   // stopped, never lost: the words said so far go to the field
  if (live) parkLive("floor");
  if (busyHere) {
    floorNote = {id, topic: topicOf(id)};
    paintAll();
  }
}
// Resume here: this call takes the voice back and plays on from where it stopped. No button on the page calls it now
// (test_call_calls.py does). A play the reader starts, so it goes through readerPlays() and leaves following as it is.
function resumeHere() {
  floorNote = null;
  if (current && audio.paused) { readerPlays(current); takeVoice(); audio.play().catch(playFailed); }
  paintAll();
}
// Two calls that hear one voice claim the floor at once, and each hears the other's claim. Yielding to
// it here would leave neither listening; the server keeps the later claim, and the next poll yields.
if (floorChannel) floorChannel.onmessage = ev => {
  const id = ev.data && ev.data.call;
  if (id && id !== CFG.call && performance.now() - floorTakenAt > FLOOR_CROSS_MS) yieldFloor(id);
};
audio.addEventListener("play", () => {
  if (current && (current.id !== heardSent || view.floor_call !== CFG.call)) { heardSent = current.id; takeFloor(current.id); }
});

// ---- the state of a call, in words ---------------------------------------------
// One vocabulary for every call: this page's own call (hereInfo) and the others (callInfo, from view.calls). A state has a
// key (its glyph and colour), a word, and a rank: the lower, the more it needs the user. home.html (the All calls page)
// says the same words; test_call_calls.py holds the two together. Colour is never the only carrier: the glyph and the word go with it.
const CALL_NEED = ["stalled", "new", "answering", "playing", "talking", "waiting", "ended"];
const NEEDS_YOU = ["stalled", "new"];
const stateKind = key => ({key, rank: CALL_NEED.indexOf(key)});
// An other call, from the server's summary of it: {unheard, ended, stalled, working, floor, last_at}.
function callInfo(c) {
  if (c.unheard) return {...stateKind("new"), word: tn("c.new", c.unheard)};
  if (c.ended) return {...stateKind("ended"), word: t("c.ended")};
  if (c.stalled) return {...stateKind("stalled"), word: t("c.stalled")};
  if (c.working) return {...stateKind("answering"), word: t("c.answering")};
  if (c.floor) return {...stateKind("talking"), word: t("c.talking")};
  return {...stateKind("waiting"), word: t("c.waiting")};
}
function callState(c) { return callInfo(c).word; }
// This call, from the page's own state (the server's list leaves it out).
function hereInfo() {
  if (view.ended) return {...stateKind("ended"), word: t("c.ended")};
  if (view.stalled) return {...stateKind("stalled"), word: t("c.stalled")};
  if (recorder || (live && live.speech)) return {...stateKind("talking"), word: t("c.listening")};
  if (busy || view.working || waitActive()) return {...stateKind("answering"), word: t("c.answering")};
  if (current && !audio.paused) return {...stateKind("playing"), word: t("c.playing")};
  return {...stateKind("waiting"), word: t("c.waiting")};
}
// The other calls that need the user, the one that needs them most first (then the one that has waited longest).
function callsNeedingYou() {
  return (view.calls || []).map(c => ({c, info: callInfo(c)})).filter(x => NEEDS_YOU.includes(x.info.key))
    .sort((a, b) => a.info.rank - b.info.rank || (a.c.last_at || 0) - (b.c.last_at || 0) || (a.c.started || 0) - (b.c.started || 0));
}
// What the Notes button says about the other notes: "other", since none of these is the note on the screen.
function otherCallsText(n) { return n ? tn("others", n) : ""; }
// How long ago, in the fewest characters: now, 5m, 2h, 3d.
function ageText(seconds) {
  const s = Math.max(0, seconds || 0);
  return s < 45 ? t("age.now") : s < 3600 ? t("age.m", {n: Math.max(1, Math.round(s / 60))}) : s < 86400 ? t("age.h", {n: Math.floor(s / 3600)}) : t("age.d", {n: Math.floor(s / 86400)});
}
// The answers of this call that arrived while the user was not looking and have not been played.
function unheardHere() { return view.entries.filter(e => e.who === "claude" && e.id > Math.max(view.heard_upto ?? -1, shownUpto)); }
let shownUpto = -1;         // the newest answer that was in the list while this tab was in sight: it was not missed
function noteShown() {
  if (document.visibilityState !== "visible") return;
  for (const e of view.entries) if (e.who === "claude" && e.id > shownUpto) shownUpto = e.id;
}

// ---- the Notes popover: the notes waiting for you, this note, and the way to all of them --------------------
// One button in the title (#notesbtn) with a blue count of the other notes that need you. It opens a small card: "Waiting for you" (each
// with what it needs, how long ago, and the machine's name while there are two), "This note", and "All notes" (the list, /notes).
const GLYPH_ATTR = 'viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"';
const STATE_GLYPHS = {
  stalled: '<path d="M8 2.2 14.5 13.5h-13z"/><path d="M8 6.4v3.3M8 11.7v.1"/>',
  new: '<circle cx="8" cy="8" r="3.4" fill="currentColor" stroke="none"/>',
  answering: '<path d="M8 2a6 6 0 1 0 6 6"/>',
  playing: '<path d="M3.5 6v4M8 3v10M12.5 6v4"/>',
  talking: '<path d="M3.5 6v4M8 3v10M12.5 6v4"/>',
  paused: '<path d="M5.5 3.5v9M10.5 3.5v9"/>',
  waiting: '<path d="M2.5 3.5h11v7H7.6L4.5 13v-2.5h-2z"/>',
  ended: '<circle cx="8" cy="8" r="6"/><path d="M5.3 8.2l2 2 3.4-4"/>',
};
const glyphOf = key => `<svg ${GLYPH_ATTR}>${STATE_GLYPHS[key] || STATE_GLYPHS.waiting}</svg>`;
const NOTE_ICON = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/></svg>';
// A row: a note waiting for you (a link), or this one (not a link). Its box says what it needs: a number of new answers, "!" for a stall.
function callRow(c, info, here) {
  const a = document.createElement(here ? "div" : "a");
  if (!here) a.href = "/c/" + encodeURIComponent(c.id); else a.setAttribute("aria-current", "true");
  a.className = "callrow" + (here ? " here" : "") + (NEEDS_YOU.includes(info.key) ? " needs" : ""); a.dataset.state = info.key;
  const g = document.createElement("span"); g.className = "cg";
  if (here) g.innerHTML = NOTE_ICON;
  else if (info.key === "new") g.textContent = String(c.unheard);
  else if (info.key === "stalled") g.textContent = "!";
  else g.innerHTML = glyphOf(info.key);
  const m = document.createElement("span"); m.className = "cm";
  const topic = document.createElement("span"); topic.className = "ct"; topic.textContent = c.topic;
  const s = document.createElement("span"); s.className = "cs"; s.textContent = here ? (info.key === "waiting" ? t("n.here") : t("c.here", {word: info.word})) : info.word;
  m.append(topic, s);
  const tag = machineTag(here ? CFG.machine : c.machine || CFG.machine);
  const age = document.createElement("span"); age.className = "ca";
  age.textContent = [here ? "" : ageText(serverNow() - (c.last_at || c.started || 0)), tag].filter(Boolean).join(" · ");
  a.title = c.topic + " · " + (here ? t("c.thiscall") : "") + info.word; a.append(g, m, age);
  return a;
}
function paintCalls() {
  const nav = $("notelist"), here = hereInfo(), need = callsNeedingYou();
  const sig = JSON.stringify([uiLang, CFG.topic, !!CFG.token, here.key, here.word, CFG.machine, twoMachines(),
    need.map(x => [x.c.id, x.c.topic, x.c.machine, x.c.unheard, x.info.key, x.info.word, ageText(serverNow() - (x.c.last_at || x.c.started || 0))])]);
  if (nav.dataset.sig === sig) return;
  nav.dataset.sig = sig;
  const head = key => { const h = document.createElement("h4"); h.textContent = t(key); return h; };
  const out = [];
  if (need.length) { out.push(head("n.waiting")); for (const x of need) out.push(callRow(x.c, x.info, false)); }
  else { const none = document.createElement("p"); none.className = "nnone"; none.textContent = t("n.none"); out.push(none); }
  if (CFG.token) out.push(head("n.thisnote"), callRow({id: CFG.call, topic: CFG.topic}, here, true));
  const all = document.createElement("a"); all.href = "/notes"; all.className = "callsall"; all.textContent = t("n.all") + " \u2192";
  const foot = document.createElement("div"); foot.className = "callsfoot"; foot.append(all);
  out.push(foot);
  nav.replaceChildren(...out);
}
// Ages count up: the open popover repaints once a half minute, and only while it is open.
let callsClock = 0;
function paintCallsClock() {
  const open = !$("pNotes").hidden;
  if (open && !callsClock) callsClock = setInterval(() => { paintCalls(); paintCallsButton(); }, 30000);
  else if (!open && callsClock) { clearInterval(callsClock); callsClock = 0; }
}

// ---- the tab: title and icon carry the call's state ------------------------------------------
// Another tab shows what this one is doing: the state word first (a tab strip cuts the end), the count of answers
// missed in front of the topic. Driven by the poll, so a tab out of sight keeps it current; no clock, since a hidden tab's timers slow down.
function tabState() {
  const here = hereInfo(), missed = unheardHere().length;
  if (here.key === "ended" || here.key === "stalled" || here.key === "talking" || here.key === "answering" || here.key === "playing") {
    return {key: here.key, word: here.word, count: 0};
  }
  if (missed) return {key: "new", word: t("tab.new"), count: missed};
  return {key: "idle", word: "", count: 0};
}
function tabTitle(t, topic) { return t.key === "idle" ? tabName(topic) : (t.count ? "(" + t.count + ") " : "") + t.word + " · " + topic; }
// The icon is a 32 px disc in the state's colour with its glyph, drawn as SVG (nothing to fetch, nothing to measure).
const FAV = {
  idle: ["#1967D2", '<circle cx="16" cy="16" r="5.2" fill="#fff"/>'],
  answering: ["#1967D2", '<path d="M16 7a9 9 0 1 0 9 9" fill="none" stroke="#fff" stroke-width="3.2" stroke-linecap="round"/>'],
  playing: ["#188038", '<path d="M10 13v6M16 9v14M22 13v6" fill="none" stroke="#fff" stroke-width="3.2" stroke-linecap="round"/>'],
  talking: ["#D93025", '<rect x="12.5" y="8" width="7" height="11" rx="3.5" fill="#fff"/><path d="M9.5 16a6.5 6.5 0 0 0 13 0M16 22.5v2.5" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round"/>'],
  stalled: ["#F9AB00", '<path d="M16 8v10M16 22.6v.1" fill="none" stroke="#202124" stroke-width="3.6" stroke-linecap="round"/>'],
  ended: ["#80868B", '<path d="M10 16.5l4 4 8-9" fill="none" stroke="#fff" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>'],
};
function tabIcon(t) {
  const [bg, glyph] = t.key === "new"
    ? ["#1967D2", `<text x="16" y="22.5" font-family="Arial,sans-serif" font-size="19" font-weight="700" text-anchor="middle" fill="#fff">${t.count > 9 ? "9+" : t.count}</text>`]
    : FAV[t.key] || FAV.idle;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><circle cx="16" cy="16" r="15" fill="${bg}"/>${glyph}</svg>`;
  return "data:image/svg+xml," + encodeURIComponent(svg);
}
let tabSig = "";
function paintTab() {
  const t = tabState(), sig = t.key + "|" + t.count + "|" + uiLang + "|" + CFG.topic;   // the name too: a new note takes its first words
  if (sig === tabSig) return;
  tabSig = sig;
  document.title = tabTitle(t, CFG.topic);
  const link = $("favicon");
  if (link) { link.type = "image/svg+xml"; link.href = tabIcon(t); }
}

// ---- the hooks this file owns -----------------------------------------------
// The Notes button and its count, painted from paintPill(): always there; the blue count says how many other notes need you
// (amber when one is stalled). The words go in the name and the tooltip.
function paintCallsButton() {
  const need = callsNeedingYou(), btn = $("notesbtn"), dot = $("notesdot");
  dot.hidden = !need.length;
  dot.textContent = need.length ? String(need.length) : "";
  const top = need.length ? need[0].info.key : "";
  btn.dataset.need = top;
  const words = need.map(x => t("c.in", {word: x.info.word, topic: x.c.topic})).join("; ");
  const label = need.length ? t("c.label", {text: otherCallsText(need.length), words}) : t("head.notes");
  if (btn.getAttribute("aria-label") !== label) { btn.setAttribute("aria-label", label); btn.title = need.length ? otherCallsText(need.length) : t("head.notes"); }
  paintCallsClock();
  // paintPill runs on every tick of the audio: the strip, the popover's rows and the tab follow what the page does at once
  // (a board pinned from the stage, a play, a pause) with nothing to repaint while the words are the same.
  paintCalls(); paintTab();
}
registerPop("notesbtn", "pNotes");
// A new view arrived: `before` is the one it replaces. The tab's title and icon, and a word to the live region when another call
// has a new answer. The floor note goes when the voice is back here.
function callsOnView(before) {
  if (floorNote && view.floor_call === CFG.call) floorNote = null;
  // The note's name: an item started as "New session" is called by its first words once there are some (Call.name on the server).
  if (view.name && view.name !== CFG.topic) {
    CFG.topic = view.name; $("topic").textContent = view.name; $("topic").title = view.name;
  }
  noteShown(); paintTab();
  const was = new Map((before.calls || []).map(c => [c.id, c.unheard || 0]));
  for (const c of view.calls || []) {
    if (was.has(c.id) && c.unheard > was.get(c.id)) announce(t("c.newin", {topic: c.topic}));
  }
}
audio.addEventListener("play", () => { if (floorNote) { floorNote = null; paintAll(); } });
document.addEventListener("visibilitychange", () => { noteShown(); paintTab(); });
