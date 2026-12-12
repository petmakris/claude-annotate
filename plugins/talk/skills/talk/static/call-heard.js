// The listening log: a panel inside the call page that lists each sound Talk heard and what it did with it (the contract is the
// server's /api/heard). It is opened by its own button and by nothing else: the page never fetches it before that press, and fetches
// only while the panel is open, when /api/state's heard_rev rises above the newest row held. A past note (CFG.readonly) has no call
// to poll: its log is read once, when the panel first opens.
const HEARD_GROUPS = ["reached", "kept", "control", "dropped", "answer"];
const hlog = {rows: new Map(), rev: 0, filter: "all", open: false, loading: false, loaded: false, failed: false, stick: true, names: {}, who: null};

// The log opens from a row of the tools behind + (a call), or from the past note's own bar (a past note has no field and so no +). It is
// there for a call and for a past note, not for the page before its first press (no call yet).
const heardOffered = () => !!(CFG.token || CFG.readonly);
$("heardrow").hidden = !heardOffered() || !!CFG.readonly;
$("heardnote").hidden = !CFG.readonly;   // an ended call has the same bar, with this one button on it
popButton("heardrow", "pHeard");
popButton("heardnote", "pHeard");
$("heardclose").onclick = ev => { ev.stopPropagation(); showPop(null); };
$("hlfilters").onclick = ev => {
  const b = ev.target.closest("button[data-f]"); if (!b) return;
  hlog.filter = b.dataset.f; paintHeard(false);
};
$("hllist").addEventListener("scroll", () => { const l = $("hllist"); hlog.stick = l.scrollHeight - l.scrollTop - l.clientHeight < 24; });

// Called by popChanged() whenever a layer opens or closes.
function heardPopChanged(now) {
  const open = now === "pHeard";
  if (open === hlog.open) return;
  hlog.open = open;
  if (!open) { closeWho(); return; }
  hlog.stick = true; paintHeard(true); fetchHeard();
}
// A new view arrived: while the panel is open and the call has heard more than the panel holds, ask for the difference.
function heardOnView() {
  // a note made on this page (Talk's plain address) has a call only from its first poll on: the button comes with it
  $("heardrow").hidden = !heardOffered() || !!CFG.readonly;
  $("heardnote").hidden = !(CFG.readonly || (CFG.token && view.ended));
  if (hlog.open && !CFG.readonly && (view.heard_rev || 0) > hlog.rev) fetchHeard();
}
async function fetchHeard() {
  if (hlog.loading || (CFG.readonly && hlog.loaded)) return;
  hlog.loading = true;
  const q = "/api/heard?since=" + hlog.rev + (CFG.readonly ? "&note=" + encodeURIComponent(CFG.note && CFG.note.id || "") : "");
  try {
    const r = CFG.readonly ? await fetch(q, {cache: "no-store"}) : await api(q);
    if (!r.ok) throw new Error(String(r.status));
    const b = await r.json();
    for (const row of b.rows || []) hlog.rows.set(row.n, row);
    hlog.rev = Math.max(hlog.rev, b.rev || 0, ...(b.rows || []).map(x => x.rev || 0));
    if (b.names) hlog.names = b.names;
    hlog.failed = false; hlog.loaded = true;
  } catch { hlog.failed = true; }
  hlog.loading = false;
  if (hlog.open) { paintHeard(true); if (!CFG.readonly && (view.heard_rev || 0) > hlog.rev && !hlog.failed) fetchHeard(); }
}

const pad2 = n => String(n).padStart(2, "0");
function heardClock(at) { const d = new Date(at * 1000); return pad2(d.getHours()) + ":" + pad2(d.getMinutes()) + ":" + pad2(d.getSeconds()); }
// The WHO column: who said it, as an avatar and a name. {av: the mark in the circle, cls: its colour, name, label: the speaker label a name can be given to}
const AVATAR_COLORS = 6;
function nameColor(name) { let h = 0; for (const ch of name) h = (h * 31 + ch.codePointAt(0)) >>> 0; return "n" + (h % AVATAR_COLORS); }
const SPARK = '<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 2l1.9 6.1L20 10l-6.1 1.9L12 18l-1.9-6.1L4 10l6.1-1.9z"/><path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/></svg>';
function heardWho(row) {
  if (row.group === "answer") { const p = typeof personaOf === "function" ? personaOf() : null; return {av: SPARK, cls: "asst", name: p && p.name || "Claude"}; }
  if (row.speaker) {
    const name = hlog.names[row.speaker];
    if (name) return {av: [...name][0].toUpperCase(), cls: nameColor(name), name, label: row.speaker};
    const n = (/\d+/.exec(row.speaker) || ["·"])[0];
    return {av: n, cls: "plain", name: row.speaker, label: row.speaker};
  }
  if (row.mode === "meeting") return {av: "?", cls: "unk", name: t("hl.who.notsure")};
  return {av: t("hl.who.you")[0], cls: "plain", name: t("hl.who.you")};
}
function heardVerdict(v) { const k = "hl.v." + v; const w = t(k); return w === k ? v : w; }
function heardRow(row) {
  const group = HEARD_GROUPS.includes(row.group) ? row.group : "dropped";
  const nowords = row.verdict === "nowords" || !String(row.text || "").trim();
  const el = document.createElement("div");
  el.className = "hlrow g-" + group + (nowords ? " nowords" : ""); el.setAttribute("role", "listitem"); el.dataset.n = row.n; el.dataset.verdict = row.verdict;
  const cell = (cls, text) => { const s = document.createElement("span"); s.className = cls; s.textContent = text; el.append(s); return s; };
  cell("hltime", heardClock(row.at));
  const who = heardWho(row), live = !!who.label && !!CFG.token && !CFG.readonly && !view.ended;
  const w = document.createElement(live ? "button" : "span"); w.className = "hlwho"; el.append(w);
  if (live) { w.type = "button"; w.setAttribute("aria-haspopup", "dialog"); w.onclick = ev => { ev.stopPropagation(); openWho(row.speaker, w); }; }
  const av = document.createElement("span"); av.className = "hlav " + who.cls; av.setAttribute("aria-hidden", "true");
  if (who.cls === "asst") av.innerHTML = who.av; else av.textContent = who.av;
  const tag = row.group === "answer" ? "" : row.source === "mic" ? "hl.tag.mic" : row.source === "computer" ? "hl.tag.pc" : "";
  if (tag) { const g = document.createElement("i"); g.className = "hltag"; g.textContent = t(tag); av.append(g); w.title = t(row.source === "mic" ? "hl.mic" : "hl.computer"); }
  const nm = document.createElement("span"); nm.className = "hlwn"; nm.textContent = who.name;
  w.append(av, nm);
  cell("hlwords", nowords ? (row.audio_s != null ? t("hl.nowords.s", {s: Number(row.audio_s).toFixed(1)}) : t("hl.nowords")) : row.text);
  cell("hlchip", heardVerdict(row.verdict));
  cell("hlwhy", row.why || "");
  const c = cell("hlconf", row.confidence == null ? "" : Math.round(row.confidence * 100) + "%");
  if (row.confidence != null) c.title = t("hl.conf", {n: Math.round(row.confidence * 100)});
  return el;
}
function paintHeard(scroll) {
  for (const b of $("hlfilters").children) b.setAttribute("aria-pressed", String(b.dataset.f === hlog.filter));
  const rows = [...hlog.rows.values()].sort((a, b) => a.n - b.n).filter(r => hlog.filter === "all" || r.group === hlog.filter);
  const list = $("hllist"), frag = document.createDocumentFragment();
  for (const r of rows) frag.append(heardRow(r));
  list.replaceChildren(frag);
  const note = $("hlnote");
  note.textContent = hlog.failed ? t("hl.fail") : hlog.loaded && !rows.length ? t("hl.empty") : "";
  note.hidden = !note.textContent;
  if (scroll !== false && hlog.stick) list.scrollTop = list.scrollHeight;
}

// ---- naming a speaker: a small popover over the panel (a live call only) ----------------------------------------------------------------
function closeWho() { const pop = $("hlwho"); if (!pop) return; const from = hlog.who && hlog.who.from; pop.remove(); hlog.who = null; if (from && from.isConnected && hlog.open) from.focus(); }
function openWho(label, from) {
  closeWho();
  const last = [...hlog.rows.values()].filter(r => r.speaker === label && String(r.text || "").trim()).sort((a, b) => b.n - a.n)[0];
  const used = [...new Set(Object.values(hlog.names))], current = hlog.names[label] || "";
  const st = {label, from, pick: current, adding: false};
  hlog.who = st;
  const pop = document.createElement("div"); pop.id = "hlwho"; pop.className = "hlwhopop"; pop.setAttribute("role", "dialog");
  const h = document.createElement("div"); h.className = "hlwh"; h.textContent = t("hl.pop.q", {label}); pop.setAttribute("aria-label", h.textContent);
  const said = document.createElement("div"); said.className = "hlwq"; said.textContent = last ? t("hl.pop.last", {text: last.text}) : "";
  const chips = document.createElement("div"); chips.className = "hlchips";
  const input = document.createElement("input"); input.type = "text"; input.className = "hlwin"; input.placeholder = t("hl.pop.ph"); input.maxLength = 40; input.hidden = true;
  input.setAttribute("aria-label", t("hl.pop.ph"));
  const hint = document.createElement("div"); hint.className = "hlwhint"; hint.textContent = t("hl.pop.hint");
  const err = document.createElement("div"); err.className = "hlwerr"; err.setAttribute("role", "alert"); err.hidden = true;
  const btns = document.createElement("div"); btns.className = "hlwbtns";
  const no = document.createElement("button"); no.type = "button"; no.className = "hlwno"; no.textContent = t("hl.pop.no"); no.onclick = closeWho;
  const save = document.createElement("button"); save.type = "button"; save.className = "hlwsave"; save.textContent = t("hl.pop.save");
  btns.append(no, save);
  const paint = () => {
    chips.replaceChildren();
    for (const n of used) { const c = document.createElement("button"); c.type = "button"; c.className = "hlchipn"; c.textContent = n; c.setAttribute("aria-pressed", String(!st.adding && st.pick === n));
      c.onclick = () => { st.pick = n; st.adding = false; paint(); }; chips.append(c); }
    const add = document.createElement("button"); add.type = "button"; add.className = "hlchipn"; add.dataset.add = "1"; add.textContent = t("hl.pop.new"); add.setAttribute("aria-pressed", String(st.adding));
    add.onclick = () => { st.adding = true; paint(); input.focus(); }; chips.append(add);
    input.hidden = !st.adding;
    save.disabled = st.adding ? !input.value.trim() : !st.pick;
  };
  input.oninput = paint;
  input.onkeydown = ev => { if (ev.key === "Enter" && !save.disabled) { ev.preventDefault(); save.click(); } };
  save.onclick = async () => {
    const name = (st.adding ? input.value : st.pick).trim(); if (!name) return;
    save.disabled = true; err.hidden = true;
    try {
      const r = await api("/api/heard/name", {method: "POST", body: JSON.stringify({speaker: label, name}), headers: {"Content-Type": "application/json"}});
      const b = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(b.error || t("http", {code: r.status}));
      hlog.names = {...hlog.names, [label]: name};
      closeWho(); paintHeard(false); fetchHeard();
    } catch (e) { err.textContent = t("hl.pop.fail", {why: e.message}); err.hidden = false; save.disabled = false; }
  };
  pop.append(h, said, chips, input, hint, err, btns);
  pop.addEventListener("keydown", ev => { if (ev.key === "Escape") { ev.stopPropagation(); ev.preventDefault(); closeWho(); } });   // Escape closes this, not the panel
  $("pHeard").append(pop); paint();
  const box = $("pHeard").getBoundingClientRect(), at = from.getBoundingClientRect();
  pop.style.left = Math.max(8, Math.min(at.left - box.left, box.width - pop.offsetWidth - 8)) + "px";
  pop.style.top = Math.max(8, Math.min(at.bottom - box.top + 6, box.height - pop.offsetHeight - 8)) + "px";
  (chips.querySelector("[aria-pressed=true]") || chips.firstChild).focus();
}
