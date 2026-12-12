// The listening log (H): a panel inside the call page that lists each sound Talk heard and what it did with it (the contract is the
// server's /api/heard). It is opened by its own button and by nothing else: the page never fetches it before that press, and fetches
// only while the panel is open, when /api/state's heard_rev rises above the newest row held. A past note (CFG.readonly) has no call
// to poll: its log is read once, when the panel first opens.
const HEARD_GROUPS = ["reached", "kept", "control", "dropped", "answer"];
const hlog = {rows: new Map(), rev: 0, filter: "all", open: false, loading: false, loaded: false, failed: false, stick: true};

// The button is there for a call and for a past note, not for the page before its first press (no call yet).
$("heardbtn").hidden = !(CFG.token || CFG.readonly);
popButton("heardbtn", "pHeard");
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
  if (!open) return;
  hlog.stick = true; paintHeard(true); fetchHeard();
}
// A new view arrived: while the panel is open and the call has heard more than the panel holds, ask for the difference.
function heardOnView() {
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
    hlog.failed = false; hlog.loaded = true;
  } catch { hlog.failed = true; }
  hlog.loading = false;
  if (hlog.open) { paintHeard(true); if (!CFG.readonly && (view.heard_rev || 0) > hlog.rev && !hlog.failed) fetchHeard(); }
}

const pad2 = n => String(n).padStart(2, "0");
function heardClock(at) { const d = new Date(at * 1000); return pad2(d.getHours()) + ":" + pad2(d.getMinutes()) + ":" + pad2(d.getSeconds()); }
function heardFrom(row) {
  const src = row.source === "mic" ? t("hl.mic") : row.source === "computer" ? t("hl.computer") : "";
  return [src || (row.group === "answer" ? t("hl.assistant") : ""), row.speaker || ""];
}
function heardVerdict(v) { const k = "hl.v." + v; const w = t(k); return w === k ? v : w; }
function heardRow(row) {
  const group = HEARD_GROUPS.includes(row.group) ? row.group : "dropped";
  const nowords = row.verdict === "nowords" || !String(row.text || "").trim();
  const el = document.createElement("div");
  el.className = "hlrow g-" + group + (nowords ? " nowords" : ""); el.setAttribute("role", "listitem"); el.dataset.n = row.n; el.dataset.verdict = row.verdict;
  const cell = (cls, text) => { const s = document.createElement("span"); s.className = cls; s.textContent = text; el.append(s); return s; };
  cell("hltime", heardClock(row.at));
  const from = heardFrom(row), f = cell("hlfrom", ""); f.textContent = "";
  for (const part of from) { if (!part) continue; const i = document.createElement("i"); i.textContent = part; f.append(i); }
  if (!f.firstChild) f.textContent = "—";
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
