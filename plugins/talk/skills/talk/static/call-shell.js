// ---- the conversation ------------------------------------------------------------------
// One list, oldest first, like a chat: each question the user asked, then the answer to it. The answer being said lights
// the word being said, and a tap on any word of any answer plays from there. Nothing else lives in the list: no cards,
// no chips, no counters. The boards are on the stage, the settings behind the gear.
const staged = (e) => !!CFG.stageUrl && (e.cues || []).some((c) => c.kind === "front");

// ---- what the conversation is made of ------------------------------------------
// Each answer with the question it answers. The questions the user has put since the last answer are kept as a list: an
// answer takes the last one (and the others it was merged with, `also`), but a reply kept as superseded answers the question
// it was written for: the one the correction names (`replaces`), else the first one the server set aside, and for an addition
// the first one asked; the later question stays open for the answer that follows. Board and note entries are not shown here.
function turnsOf(entries) {
  const turns = [];
  let open = [];
  for (const e of entries) {
    if (e.who === "you") { if (!e.withdrawn) open.push(e); }
    else if (e.who === "claude") {
      let q = null, also = [];
      if (e.superseded && !settledByRoom(e)) {
        const fix = e.superseded_kind === "addition" ? null : open.find((x) => Number.isFinite(x.replaces) && open.some((y) => y.id === x.replaces));
        q = (fix && open.find((y) => y.id === fix.replaces)) || (e.superseded_kind === "addition" ? null : open.find((x) => x.superseded)) || open[0] || null;
        open = open.filter((x) => x !== q);
      } else {
        q = open.length ? open[open.length - 1] : null;
        also = open.slice(0, -1).filter((x) => !x.superseded);
        open = [];
      }
      turns.push({a: e, q, also});
    }
  }
  return {turns, open};
}
// The name of a board, for the stage's frame title and the live region.
const boardName = (b) => b.kind === "points" ? tr("s.keypoints") : b.text;
function boardTitle(v) {
  const b = v ? view.entries.find((x) => x.who === "board" && x.view === v) : null;
  return b ? boardName(b) : "";
}

// ---- the answer the player holds: the one playing, else the newest ----------------
function lastAnswer() {
  for (let i = view.entries.length - 1; i >= 0; i--) if (view.entries[i].who === "claude") return view.entries[i];
  return null;
}
function shownAnswer() { return current ? (view.entries.find(e => e.id === current.id) || current) : lastAnswer(); }
// An answer's words, each a span a tap plays from. A tap that ends a text selection selects; it does not play, and neither
// does a tap on a link inside the word.
function wordSpan(e, i) {
  const w = e.words[i], span = document.createElement("span"); span.className = "w"; span.dataset.i = i;
  span.onclick = (ev) => { if (String(getSelection() || "").trim() || (ev && ev.target && ev.target.closest && ev.target.closest("a"))) return; playFrom(e, w[2]); };
  return span;
}
function wordSpans(e) {
  if (!e.words || !e.words.length) return [document.createTextNode(e.text)];
  const out = [];
  let pos = 0;
  e.words.forEach((w, i) => {
    if (w[0] > pos) out.push(document.createTextNode(e.text.slice(pos, w[0])));
    const span = wordSpan(e, i); span.textContent = e.text.slice(w[0], w[1]);
    out.push(span); pos = w[1];
  });
  out.push(document.createTextNode(e.text.slice(pos)));
  return out;
}
// A code block under a slim head: its language and Copy. Both are drawn from data attributes (CSS), so the answer's own text,
// which the voice reads word by word, holds nothing more than the code.
function codeBox(block, lang) {
  const box = document.createElement("div"), head = document.createElement("div"), copy = document.createElement("button");
  box.className = "mdcode"; head.className = "mdch"; head.dataset.lang = lang;
  copy.type = "button"; copy.className = "mdcopy"; copy.dataset.label = tr("code.copy"); copy.setAttribute("aria-label", tr("code.copy"));
  copy.onclick = ev => {
    ev.stopPropagation();
    copyWords(block.textContent).then(ok => { copy.dataset.label = tr(ok ? "code.copied" : "code.copy"); setTimeout(() => { copy.dataset.label = tr("code.copy"); }, 1600); });
  };
  head.append(copy); box.append(head, block);
  return box;
}
// The answer drawn as the markdown it was written in (e.marks, from md_marks in talk.py): headings, lists, code blocks, bold,
// italic, inline code and links, over the same plain text, so every word is still one span in order (the voice lights
// spans[i] for word i, and a tap plays from it). Text is only ever set as text: nothing the answer says becomes HTML.
function richNodes(e) {
  const m = e.marks;
  if (!m || !m.lines || !m.lines.length) return wordSpans(e);
  const text = e.text, words = e.words || [], inline = m.inline || [];
  let wi = 0, placed = -1;   // the next word to place, and the last one given its span
  const styled = (str, st, href) => {
    let node = document.createTextNode(str);
    for (const c of st || "") {
      const tag = c === "b" ? "strong" : c === "i" ? "em" : c === "c" ? "code" : c === "a" && href && /^https?:\/\//.test(href) ? "a" : null;
      if (!tag) continue;
      const el = document.createElement(tag); el.append(node); node = el;
      if (tag === "a") { el.href = href; el.target = "_blank"; el.rel = "noopener noreferrer"; }
    }
    return node;
  };
  const styleAt = (k) => inline.find((r) => k >= r[0] && k < r[1]) || null;
  // The characters [a, b) of one line, into `box`: cut at every word and style boundary.
  const fill = (box, a, b) => {
    const cuts = new Set([a, b]);
    for (const r of inline) { if (r[0] > a && r[0] < b) cuts.add(r[0]); if (r[1] > a && r[1] < b) cuts.add(r[1]); }
    for (const w of words) { if (w[0] > a && w[0] < b) cuts.add(w[0]); if (w[1] > a && w[1] < b) cuts.add(w[1]); }
    const at = [...cuts].sort((x, y) => x - y);
    let span = null;
    for (let n = 0; n + 1 < at.length; n++) {
      const s = at[n], t = at[n + 1], r = styleAt(s);
      const piece = styled(text.slice(s, t), r ? r[2] : "", r ? r[3] : null);
      while (wi < words.length && words[wi][1] <= s) { if (placed !== wi) { const lost = wordSpan(e, wi); lost.hidden = true; box.append(lost); } wi++; }
      if (wi < words.length && words[wi][0] <= s && s < words[wi][1]) {
        if (placed !== wi || !span) { span = wordSpan(e, wi); placed = wi; box.append(span); }
        span.append(piece);
      } else box.append(piece);
    }
  };
  const out = [], ends = m.lines.map(([start]) => { const k = text.indexOf("\n", start); return k < 0 ? text.length : k; });
  let para = null, list = null, pre = null, fenceLang = "";
  m.lines.forEach(([start, kind, num], n) => {
    const end = ends[n];
    if (kind !== "p") para = null;
    if (kind !== "ul" && kind !== "ol") list = null;
    if (kind !== "pre") pre = null;
    if (kind === "fence") {   // a fence's own line is not drawn; a word in it keeps its place as a hidden span. It names the block's language.
      const box = document.createElement("span"); box.hidden = true; fill(box, start, end); out.push(box);
      fenceLang = (/^\s*(?:`{3,}|~{3,})\s*([\w+#.-]*)/.exec(text.slice(start, end)) || [])[1] || ""; return;
    }
    if (kind === "pre") {
      if (!pre) { const block = document.createElement("pre"); pre = document.createElement("code"); block.append(pre); out.push(codeBox(block, fenceLang)); fenceLang = ""; }
      else pre.append(document.createTextNode("\n"));
      fill(pre, start, end); return;
    }
    if (kind === "h") { const h = document.createElement("div"); h.className = "mdh mdh" + Math.min(num || 1, 4); fill(h, start, end); out.push(h); return; }
    if (kind === "ul" || kind === "ol") {
      if (!list || list.dataset.kind !== kind) { list = document.createElement("ul"); list.className = "mdl" + (kind === "ol" ? " ol" : ""); list.dataset.kind = kind; out.push(list); }
      const li = document.createElement("li"); fill(li, start, end); list.append(li); return;
    }
    // A paragraph runs until a blank line or another kind of line; its lines are kept apart by a line break.
    const prev = n ? m.lines[n - 1] : null;
    if (para && prev && text.slice(ends[n - 1], start).includes("\n\n")) para = null;
    if (!para) { para = document.createElement("p"); para.className = "mdp"; out.push(para); }
    else para.append(document.createElement("br"));
    fill(para, start, end);
  });
  // A word past the last line (none should be) still gets its span, so word i stays spans[i].
  const rest = document.createElement("span"); rest.hidden = true;
  while (wi < words.length) { if (placed !== wi) rest.append(wordSpan(e, wi)); wi++; }
  if (rest.childNodes.length) out.push(rest);
  return out;
}

// ---- the list ----------------------------------------------------------------------
// Each turn's nodes are kept by answer id and rebuilt only when what they show changes, so the spans the voice lights stay put.
const turnNodes = new Map();   // answer id -> {el, sig, spans}
const qOpen = new Set();       // long questions the reader opened
const QUESTION_CHARS = 320;
// What a message the user sent has reached, as messaging apps show it: one grey tick once the server has it, two blue ticks
// once Claude has read it (its session collected the turn, or answered it). It says nothing it cannot know, unlike a spoken "Got it".
function tickState(q) {
  const f = inflight().find(x => x.id === q.id);
  return f ? (f.state === "sent" ? "sent" : "read") : "read";
}
function buildTicks(q) {
  const st = tickState(q), el = document.createElement("span");
  el.className = "ticks " + st; el.setAttribute("role", "img"); el.setAttribute("aria-label", tr(st === "sent" ? "q.sent" : "q.read"));
  el.title = tr(st === "sent" ? "q.sent" : "q.read");
  el.innerHTML = st === "sent"  // Material Symbols "done" and "done_all" (Apache 2.0), the messaging apps' ticks
    ? '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M9 16.2L4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4L9 16.2z"/></svg>'
    : '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M18 7l-1.41-1.41-6.34 6.34 1.41 1.41L18 7zm4.24-1.41L11.66 16.17 7.48 12l-1.41 1.41L11.66 19l12-12-1.42-1.41zM.41 13.41L6 19l1.41-1.41L1.83 12 .41 13.41z"/></svg>';
  return el;
}
function buildQuestion(q) {
  const b = document.createElement("div"); b.className = "q"; b.dataset.id = q.id; b.setAttribute("role", "listitem");
  const long = q.text.length > QUESTION_CHARS || q.text.split("\n").length > 6;
  const text = document.createElement("div"); text.className = "qt" + (long && !qOpen.has(q.id) ? " clamped" : ""); text.textContent = q.text;
  if (q.asked_at) b.append(text, buildAskedAt(q));   // a question heard in a meeting: when it was asked, not ticks (call-meeting.js)
  else b.append(text, buildTicks(q));
  if (long) {
    const more = document.createElement("button"); more.type = "button"; more.className = "more";
    more.textContent = tr(qOpen.has(q.id) ? "s.less" : "s.more"); more.setAttribute("aria-expanded", String(qOpen.has(q.id)));
    more.onclick = () => {
      if (qOpen.has(q.id)) qOpen.delete(q.id); else qOpen.add(q.id);
      paintConvo();   // the turn is built again: the focus stays on its button
      const again = $("turns").querySelector(`.q[data-id="${q.id}"] .more`); if (again) again.focus();
    };
    b.append(more);
  }
  return b;
}
// A meeting answer the room settled before it was said (talk.py: superseded_kind "settled by the room") is an answer to
// its question like any other, only never played; it is no correction.
function settledByRoom(a) { return !!(a && (String(a.superseded_kind || "").startsWith("settled") || a.settled || a.quiet)); }
function buildTurn(t) {
  const el = document.createElement("div"); el.className = "turn"; el.dataset.id = t.a.id;
  for (const q of [...t.also, ...(t.q ? [t.q] : [])]) el.append(buildQuestion(q));
  const a = document.createElement("div"); a.className = "a"; a.setAttribute("role", "listitem");
  a.setAttribute("aria-label", tr("s.answer", {n: t.a.n}));
  const text = document.createElement("div"); text.className = "at" + (t.a.prompt ? " promptbody" : "");
  if (t.a.prompt) { text.textContent = t.a.text; text.tabIndex = 0; text.setAttribute("aria-label", tr("prompt.name")); } else { const nodes = richNodes(t.a); if (t.a.marks && t.a.marks.lines) text.classList.add("md"); text.append(...nodes); }
  a.append(text);
  if (t.a.prompt) a.append(buildPromptActs(t.a));   // Copy and Start work (call-dictate.js)
  if (t.a.sources && t.a.sources.length) a.append(buildSources(t.a.sources));   // a persona's sources, as links (call-dictate.js)
  for (const s of t.a.stored || []) a.append(buildKept(s));                       // and what it kept in its own memory
  // A quiet line only when the answer is not an ordinary one: replaced by a correction, or not read aloud.
  let tag = "";
  if (settledByRoom(t.a)) tag = tr("s.settled");
  else if (t.a.superseded) tag = tr("s.corrected");
  else if (t.a.speech === "failed") tag = tr("s.notread", {why: t.a.speech_error || tr("s.speechfailed")});
  if (tag) {
    a.classList.add("aside");
    const line = document.createElement("p"); line.className = "tag"; line.textContent = tag;
    if (t.a.superseded) {
      const play = document.createElement("button"); play.type = "button"; play.className = "more"; play.textContent = tr("s.playanyway");
      play.onclick = () => playAnyway(t.a); line.append(" ", play);
    }
    a.append(line);
  }
  el.append(a);
  return {el, spans: [...text.querySelectorAll(".w")]};
}
const turnSig = (t) => [uiLang, t.a.text.length, t.a.prompt ? "p" : "", t.a.ask ? "a" : "", (t.a.sources || []).map((x) => x && x.title).join("/") + ":" + (t.a.stored || []).length, t.a.words?.length || 0, t.a.marks ? "m" : "", t.a.superseded ? 1 : 0, t.a.settled || t.a.quiet ? 1 : 0, t.a.speech === "failed" ? t.a.speech_error || 1 : 0,
  t.q ? t.q.id + ":" + t.q.text.length + ":" + qOpen.has(t.q.id) + ":" + (t.q.asked_at || "") : "", t.also.map((q) => q.id + ":" + qOpen.has(q.id)).join(",")].join("|");
function paintConvo() {
  const {turns, open} = turnsOf(view.entries), list = $("turns");
  const keep = new Set(), order = [];   // order: each turn's element and the time it began, for the heard lines of a meeting to fall between
  for (const t of turns) {
    keep.add(t.a.id);
    const sig = turnSig(t);
    let node = turnNodes.get(t.a.id);
    if (!node || node.sig !== sig) {
      const built = buildTurn(t);
      if (node) node.el.replaceWith(built.el);
      node = {...built, sig}; turnNodes.set(t.a.id, node);
      if (current && current.id === t.a.id) { lastK = -2; lastWord = null; }
    }
    order.push({el: node.el, at: turnBegan(t)});
  }
  for (const [id, node] of turnNodes) if (!keep.has(id)) { node.el.remove(); turnNodes.delete(id); }
  // The questions no answer has taken yet: the last ones in the list, under the newest answer.
  const pending = open.filter((q) => !q.superseded);
  const psig = uiLang + pending.map((q) => q.id + ":" + q.text.length + ":" + qOpen.has(q.id) + ":" + tickState(q) + ":" + (q.asked_at || "")).join(",");
  let tail = $("openqs");
  if (!tail) { tail = document.createElement("div"); tail.id = "openqs"; tail.className = "turn"; }
  if (tail.dataset.sig !== psig) { tail.dataset.sig = psig; tail.replaceChildren(...pending.map(buildQuestion)); }
  order.push({el: tail, at: pending.length ? Math.min(...pending.map((q) => Number.isFinite(q.at) ? q.at : Infinity)) : Infinity});
  const placed = meetingMerge(order);   // the lines heard in a meeting stand between the turns, by time (call-meeting.js)
  let prev = null;
  for (const el of placed) {
    const want = prev ? prev.nextSibling : list.firstChild;
    if (want !== el) list.insertBefore(el, want);
    prev = el;
  }
  $("empty").hidden = !!turns.length || !!pending.length || waitActive() || meetingShown();
}
const turnBegan = (t) => Math.min(...[...t.also, ...(t.q ? [t.q] : []), t.a].map((x) => Number.isFinite(x.at) ? x.at : Infinity));

// ---- the list follows the voice ---------------------------------------------------
// The word being said stays in view while the reader leaves the list alone. Scrolled away, a small round button brings it back.
let convoFollow = true, ownScroll = 0;
function scrollConvo(top, now = false) {
  const box = $("convo");
  if (Math.abs(box.scrollTop - top) < 2) return;
  ownScroll = performance.now();
  box.scrollTo({top, behavior: now || reduced.matches ? "auto" : "smooth"});
}
const toBottom = (now) => scrollConvo($("convo").scrollHeight, now === true);
function inView(el) {
  const box = $("convo").getBoundingClientRect(), r = el.getBoundingClientRect();
  return r.bottom > box.top + 8 && r.top < box.bottom - 8;
}
function followVoice(force) {
  if (!(convoFollow || force) || !lastWord) return;
  const box = $("convo"), r = lastWord.getBoundingClientRect(), b = box.getBoundingClientRect();
  if (force || r.top < b.top + 24 || r.bottom > b.bottom - 24) scrollConvo(Math.max(0, box.scrollTop + r.top - b.top - b.height * 0.35));
}
$("convo").addEventListener("scroll", () => {
  if (performance.now() - ownScroll < 900) return;   // a scroll this page made
  convoFollow = !lastWord || audio.paused || inView(lastWord);
  paintJump();
}, {passive: true});
function paintJump() { $("jump").hidden = convoFollow || !current || audio.paused; }
$("jump").onclick = () => { convoFollow = true; followVoice(true); paintJump(); };

// ---- the word being said --------------------------------------------------------
let lastWord = null, lastK = -2, lastTurn = null;
function readingSpans() { const n = current && turnNodes.get(current.id); return n ? n.spans : []; }
function highlight() {
  const e = current;
  let k = -1;
  if (e && e.words && e.words.length && !audio.ended) {
    if (audio.currentTime > 0) k = wordAt(e, audio.currentTime);
    const unheard = !sent && e.id > (view.heard_upto ?? -1);
    if (audio.currentTime > 0 || (cueSync && ((sent && sent.id === e.id) || unheard))) {
      const lead = wordAt(e, audio.currentTime + LEAD_S * (audio.playbackRate || 1));
      syncStage(e, Math.min(lead >= 0 ? e.words[lead][0] : -1, heldAt(e) - 1));
    }
    if (audio.currentTime > 0) caption(e, audio.currentTime);
    checkStop(e);
    yieldCheck(e);   // a meeting answer stops at the end of the sentence when someone talks over it (call-meeting.js)
  }
  paintReader();
  const node = current && turnNodes.get(current.id), turn = node ? node.el : null;
  if (lastTurn && lastTurn !== turn) {
    lastTurn.classList.remove("reading");
    for (const w of lastTurn.querySelectorAll(".w.said, .w.now-word")) w.classList.remove("said", "now-word");
    lastK = -2;
  }
  lastTurn = turn;
  if (typeof hfLight === "function") hfLight(k);   // the hands-free cover lights the same word (call-handsfree.js)
  const reading = !!turn && k >= 0;
  if (turn) turn.classList.toggle("reading", reading);
  if (!reading) k = -1;
  if (k === lastK) return;
  lastK = k;
  const spans = readingSpans();
  for (let i = 0; i < spans.length; i++) spans[i].classList.toggle("said", i < k);
  if (lastWord) lastWord.classList.remove("now-word");
  lastWord = k >= 0 ? spans[k] || null : null;
  if (lastWord) { lastWord.classList.add("now-word"); followVoice(false); }
}

// ---- the player ---------------------------------------------------------------------
// One round button, the position and the time. It acts on the answer that plays, else the newest; while that answer's voice
// is being made the button turns. Speed, the sentence steps and everything else are keys or settings.
$("playpause").onclick = togglePlay;
$("seek").oninput = () => { wholeSrc(); audio.currentTime = Number($("seek").value); paintPill(); };
for (const ev of ["play", "pause", "ended", "durationchange", "loadedmetadata"]) audio.addEventListener(ev, paintAll);
audio.addEventListener("timeupdate", paintPill);
// The frame loop does not run in a tab out of sight: the audio's own timeupdate still does, so a hidden tab stops at a check too.
audio.addEventListener("timeupdate", () => { if (current) { const e = view.entries.find(x => x.id === current.id) || current; checkStop(e); yieldCheck(e); } });
audio.addEventListener("play", startHighlight);
for (const ev of ["pause", "ended"]) audio.addEventListener(ev, stopHighlight);
audio.addEventListener("seeked", () => { if (audio.paused) highlight(); });
function paintTransport() {
  const e = shownAnswer(), making = !!e && (e.speech === "pending" || e.speech === "making");
  const shown = !recorder && !!e && (playable(e) || making) && !view.ended;
  $("player").hidden = !shown;
  if (!shown) return;
  const pp = $("playpause");
  pp.disabled = making; pp.classList.toggle("making", making); pp.classList.toggle("playing", !audio.paused);
  const label = making ? tr("s.st.voice") : tr(!audio.paused ? "s.pp.pause" : "s.pp.play");
  if (pp.getAttribute("aria-label") !== label) { pp.setAttribute("aria-label", label); pp.title = label + (making ? "" : " · Space"); }
  const d = current ? lengthNow() : 0, at = current ? audio.currentTime || 0 : 0;
  $("seek").max = d; $("seek").value = at; $("seek").disabled = !current;
  $("seek").style.setProperty("--p", (d ? 100 * at / d : 0) + "%");
  $("seek").setAttribute("aria-valuetext", current ? fmt(at) + " / " + fmt(d) : "");
  // while an answer is under way the time left; before it starts and after it ends its length
  $("time").textContent = !current || !d ? "" : at > 0 && at < d - 0.05 ? "−" + fmt(d - at) : fmt(d);
}

// ---- the hooks -----------------------------------------------------------------------
function relabelShell() {
  for (const node of turnNodes.values()) node.el.remove();   // every turn is built again in the new words: the old ones go
  turnNodes.clear(); $("empty").textContent = tr("list.empty");
}
function render() {
  paintCalls();
  paintAll();
  if (audio.paused) highlight(); else paintReader();
}
// A new view arrived: `before` is the one it replaces. A question sent or an answer come brings the end of the list into view.
function showTopOf(id) {
  const node = turnNodes.get(id), box = $("convo");
  if (!node) return;
  scrollConvo(box.scrollTop + node.el.getBoundingClientRect().top - box.getBoundingClientRect().top - 8, true);
}
function shellOnView(before) {
  const count = (v, who) => (v.entries || []).filter((e) => e.who === who).length;
  if (count(view, "claude") > count(before, "claude") || count(view, "you") > count(before, "you")) {
    const first = before.v === -1;   // the page just opened: straight to the end, no glide through the whole call
    const newest = view.entries.filter((e) => e.who === "claude").pop();
    if (newest && newest.prompt && !view.entries.some((e) => e.who === "you" && e.id > newest.id) && count(view, "claude") > count(before, "claude")) {
      // A refined prompt is read from its first line: the list shows its top, never the end of a prompt taller than the panel.
      convoFollow = false; requestAnimationFrame(() => showTopOf(newest.id));
      return;
    }
    convoFollow = true; requestAnimationFrame(() => toBottom(first));
  }
}
