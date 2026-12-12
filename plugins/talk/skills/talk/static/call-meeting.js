// Meeting (M): what the page shows of a meeting the Mac's ears are in. It reads `view.meeting`, `view.release`, `view.yield` and
// `view.held` (the server's state, talk.py) and starts nothing: the one way in is the Meeting button under the Hands-free switch
// (call-handsfree.js), which tells the server; the notes, the lines heard and the answers only follow what the server says.
//
//   meetingOf() / meetingRunning()   the state's meeting, and whether it is on
//   paintMeeting()                   the notes on the stage (a phone: at the top of the panel), the green line's words, the end
//   meetingMerge(order)              the turns' elements with the lines heard between them, by time (call-shell.js paintConvo)
//   meetingHeld(e)                   an answer whose voice waits for a gap in the room (state `release`): maybeAutoplay leaves it
//   yieldCheck(e)                    state `yield`: the voice stops at the end of the sentence it is in, and goes on when it clears

const meetingOf = () => (view && view.meeting && typeof view.meeting === "object" ? view.meeting : null);
const meetingRunning = () => { const m = meetingOf(); return !!(m && m.on); };
const heardLines = () => {
  const m = meetingOf();
  return m && Array.isArray(m.heard) ? m.heard.filter(x => x && typeof x.text === "string" && Number.isFinite(x.at)).sort((a, b) => a.at - b.at || (a.id || 0) - (b.id || 0)) : [];
};
const meetingShown = () => meetingRunning() || heardLines().length > 0;
const clockOf = (at) => { const d = new Date(at * 1000), p = (n) => String(n).padStart(2, "0"); return p(d.getHours()) + ":" + p(d.getMinutes()); };
const meetingMinutes = () => { const m = meetingOf(); return m && Number.isFinite(m.since) ? Math.max(0, Math.floor((serverNow() - m.since) / 60)) : 0; };
// The green line's words under "Hands-free".
function meetingLine() {
  const m = meetingOf();
  return m && m.paused ? t("hf.line.paused") : t("hf.line.meeting", {n: meetingMinutes()});
}
// A meeting question's time, under its bubble, where an ordinary question has its ticks.
function buildAskedAt(q) {
  const el = document.createElement("span"); el.className = "qwho"; el.textContent = t("mt.askedat", {time: clockOf(q.asked_at)});
  return el;
}
// The release of a meeting answer: `release` names an answer with false while the room is still talking.
const meetingHeld = (e) => !!view.release && typeof view.release === "object" && view.release[e.id] === false;

// ---- the lines heard, between the turns -------------------------------------------------------------------------------------
const heardNodes = new Map();   // first line's id -> {el, sig}
function heardNode(group) {
  const key = group[0].id !== undefined ? group[0].id : "t" + group[0].at;
  const sig = uiLang + group.map(x => x.at + ":" + x.text).join("|");
  let node = heardNodes.get(key);
  if (!node || node.sig !== sig) {
    const el = document.createElement("div"); el.className = "heardgrp"; el.setAttribute("role", "group"); el.setAttribute("aria-label", t("mt.heard"));
    for (const x of group) {
      const row = document.createElement("div"); row.className = "heard"; row.setAttribute("role", "listitem");
      const at = document.createElement("span"); at.className = "t"; at.textContent = clockOf(x.at);
      const tx = document.createElement("span"); tx.textContent = x.text;
      row.append(at, tx); el.append(row);
    }
    if (node) node.el.replaceWith(el);
    node = {el, sig}; heardNodes.set(key, node);
  }
  return {key, el: node.el};
}
// `order`: [{el, at}] the turns in the list's order and the second each began. A line goes before the first turn that began after it.
function meetingMerge(order) {
  const lines = heardLines(), out = [], used = new Set();
  let i = 0;
  const upTo = (until) => {
    const group = [];
    while (i < lines.length && lines[i].at < until) group.push(lines[i++]);
    if (group.length) { const n = heardNode(group); used.add(n.key); out.push(n.el); }
  };
  for (const o of order) { upTo(o.at); out.push(o.el); }
  upTo(Infinity);
  for (const [key, node] of heardNodes) if (!used.has(key)) { node.el.remove(); heardNodes.delete(key); }
  return out;
}

// ---- the notes ----------------------------------------------------------------------------------------------------------------
function buildNotes(m) {
  const title = document.createElement("h2"); title.textContent = $("topic").textContent || t("mt.title");
  const sub = document.createElement("p"); sub.className = "ms";
  const dot = document.createElement("span"); dot.className = "dot"; dot.setAttribute("aria-hidden", "true");
  const words = document.createElement("span"); words.textContent = t(m.paused ? "mt.paused" : "mt.live", {n: meetingMinutes()});
  sub.append(dot, words); sub.classList.toggle("paused", !!m.paused);
  const list = document.createElement("ol");
  const notes = Array.isArray(m.notes) ? m.notes.filter(x => x && typeof x.text === "string") : [];
  notes.forEach((n, k) => {
    const li = document.createElement("li"); if (k === notes.length - 1) li.className = "new";
    const at = document.createElement("span"); at.className = "t"; at.textContent = Number.isFinite(n.at) ? clockOf(n.at) : "";
    li.append(at, n.text); list.append(li);
  });
  const nodes = [title, sub];
  if (notes.length) nodes.push(list);
  else { const none = document.createElement("p"); none.className = "mnone"; none.textContent = t("mt.none"); nodes.push(none); }
  return nodes;
}
function paintNotes(el, m) {
  const on = !!m && !view.ended;
  if (el.hidden === on) el.hidden = !on;
  if (!on) { el.dataset.sig = ""; return; }
  const notes = Array.isArray(m.notes) ? m.notes : [];
  const sig = [uiLang, $("topic").textContent, m.paused ? 1 : 0, meetingMinutes(), notes.map(n => n && n.at + ":" + n.text).join("|")].join("§");
  if (el.dataset.sig === sig) return;
  el.dataset.sig = sig;
  el.replaceChildren(...buildNotes(m));
}

// ---- yielding -------------------------------------------------------------------------------------------------------------------
let yielded = null;   // the answer's id the voice stopped for, at a sentence's end, because the room began to talk
function yieldCheck(e) {
  if (!view.yield || audio.paused || !e || e.id === undefined) return;
  if (!e.words || !e.words.length) { yielded = e.id; audio.pause(); return; }   // no timings: it stops at once
  const t0 = audio.currentTime, k = wordAt(e, t0);
  if (k < 0) return;
  const [, to] = hfSentenceOf(e, k);
  let last = k;
  e.words.forEach((w, i) => { if (w[0] < to) last = Math.max(last, i); });
  if (t0 >= e.words[last][3] - 0.02) { yielded = e.id; audio.pause(); }
}
// The room went quiet again (`yield` cleared by "<name>, go on"): the voice goes on where it stopped.
let stopSeen = null;   // meeting.stop as last seen: it goes up by one at each "<name>, stop", which cuts the voice at once
function stopOnView() {
  const m = view.meeting, n = m && Number.isFinite(m.stop) ? m.stop : null;
  if (stopSeen !== null && n !== null && n > stopSeen && !audio.paused) { yielded = current ? current.id : null; audio.pause(); }
  stopSeen = n;
}
function yieldOnView() {
  stopOnView();
  if (yielded === null) return;
  if (view.yield) return;
  const id = yielded; yielded = null;
  if (!current || current.id !== id || audio.ended || !audio.paused || recorder) return;
  readerPlays(current); takeVoice(); audio.play().catch(playFailed);
}

// ---- the page ---------------------------------------------------------------------------------------------------------------------
// Hands-free in Meeting ends when the server says the meeting is over (the ears failed, it was stopped elsewhere): the page saw it on first.
function meetingSync() {
  if (!hf || hf.mode !== "meeting") return;
  const m = meetingOf();
  if (m && m.on) { hf.seenOn = true; return; }
  if (hf.seenOn && m) hfEnd(m.ears && m.ears.ok === false && m.ears.why ? String(m.ears.why) : "");
}
let minuteTimer = 0;
function paintMeeting() {
  meetingSync();
  const m = meetingRunning() ? meetingOf() : null;
  paintNotes($("mnotes"), m); paintNotes($("mnotesp"), m);
  yieldOnView();
  // The minutes in the notes' header move on their own; the page asks nothing of the server for them.
  if (m && !minuteTimer) minuteTimer = setInterval(() => { if (meetingRunning()) paintMeeting(); else { clearInterval(minuteTimer); minuteTimer = 0; } }, 20000);
}
