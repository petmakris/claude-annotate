"use strict";
// Skills: every Claude Code skill the machines can reach, as a tree of machine > source > skill > file > section > rule
// (GET /api/skills: fleet_skills.py reads each machine, the server puts them together). The page reads when the tab
// opens and when Refresh is pressed; nothing polls. The one write is a question about a row (POST /api/skills/ask).
// Loaded after app.js, so el(), sicon(), ICONS, flash(), getJSON() and post() are there; it runs in its own scope.
// Every value reaches the page through textContent, never as markup.

(() => {
// Icons: Lucide 1.47.0 (ISC license), path data copied unchanged from lucide-react's icon files.
Object.assign(ICONS, {
  "zap": [["path", { d: "M15.914 4a1.5 1.5 0 00-2.474-1.561l-9 9A1.5 1.5 0 005.5 14h4.002a.5.5 0 01.471.666L8.086 20a1.5 1.5 0 002.475 1.56l9-9A1.5 1.5 0 0018.5 10h-3.997a.5.5 0 01-.472-.667z" }]],
  "file-text": [["path", { d: "M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z" }], ["path", { d: "M14 2v5a1 1 0 0 0 1 1h5" }], ["path", { d: "M10 9H8" }], ["path", { d: "M16 13H8" }], ["path", { d: "M16 17H8" }]],
  "file": [["path", { d: "M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z" }], ["path", { d: "M14 2v5a1 1 0 0 0 1 1h5" }]],
  "align-left": [["path", { d: "M21 5H3" }], ["path", { d: "M15 12H3" }], ["path", { d: "M17 19H3" }]],
  "table": [["path", { d: "M12 3v18" }], ["rect", { width: "18", height: "18", x: "3", y: "3", rx: "2" }], ["path", { d: "M3 9h18" }], ["path", { d: "M3 15h18" }]],
  "code": [["path", { d: "m16 18 6-6-6-6" }], ["path", { d: "m8 6-6 6 6 6" }]],
  "minus": [["path", { d: "M5 12h14" }]],
  "monitor": [["rect", { width: "20", height: "14", x: "2", y: "3", rx: "2" }], ["path", { d: "M8 21h8" }], ["path", { d: "M12 17v4" }]],
  "chevrons-up-down": [["path", { d: "m7 15 5 5 5-5" }], ["path", { d: "m7 9 5-5 5 5" }]],
  "chevrons-down-up": [["path", { d: "m7 20 5-5 5 5" }], ["path", { d: "m7 4 5 5 5-5" }]],
  "arrow-left": [["path", { d: "m12 19-7-7 7-7" }], ["path", { d: "M19 12H5" }]],
  "package": [["path", { d: "M11 21.73a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73z" }], ["path", { d: "M12 22V12" }], ["path", { d: "m3.3 7 7.703 4.734a2 2 0 0 0 1.994 0L20.7 7" }], ["path", { d: "m7.5 4.27 9 5.15" }]],
});

const KIND = {  // node kind -> icon, word
  machine: ["monitor", "Machine"], source: ["package", "Source"], skill: ["zap", "Skill"], file: ["file-text", "File"],
  sec: ["align-left", "Section"], rule: ["circle-dot", "Rule"], para: ["align-left", "Text"], table: ["table", "Table"],
  row: ["minus", "Row"], code: ["code", "Code"],
};
const SOURCE_WORD = { "plugin": "Plugin", "profile plugin dir": "Profile dir", "user skills": "User skills" };
const SHOWN_MAX = 1500;
const ASK_TEXT_MAX = 16000;
const SK = { data: null, nodes: [], byId: new Map(), open: new Set(), sel: null, q: "", loading: false, asked: new Map(), from: null };
let storedSel = "";
try { storedSel = localStorage.getItem("fleet-skills-sel") || ""; } catch (e) { /* private mode */ }
try { SK.open = new Set(JSON.parse(localStorage.getItem("fleet-skills-open") || "[]")); } catch (e) { /* private mode */ }
let storedOpen = SK.open.size > 0;
const skmsg = (text, bad) => flash("sk-msg", text, bad);
const narrow = () => matchMedia("(max-width: 860px)").matches;
const saveOpen = () => { try { localStorage.setItem("fleet-skills-open", JSON.stringify([...SK.open])); } catch (e) { /* private mode */ } };

function index(list, parent, depth) {
  const used = new Set();
  for (const n of list) {
    let id = (parent ? parent.id + "›" : "") + n.t;
    while (used.has(id)) id += "·";
    used.add(id);
    n.id = id; n.p = parent; n.d = depth; n.c = n.c || [];
    n.trail = (parent ? parent.trail : []).concat(n.t);
    n.hay = (n.t + " " + (n.x || "") + " " + (n.kind || "")).toLowerCase();
    SK.nodes.push(n); SK.byId.set(id, n);
    index(n.c, n, depth + 1);
  }
}
const total = (n) => (n.tot === undefined ? (n.tot = n.c.reduce((a, c) => a + 1 + total(c), 0)) : n.tot);
const skillCount = () => SK.nodes.filter((n) => n.k === "skill").length;

// What Claude reads of a thing, and when.
function readTag(n) {
  if (n.k === "skill") {
    const off = n.p && n.p.enabled === false;
    if (n.typed) return ["Typed only", "typed", "Runs only when typed: its description is not in the session"];
    if (off) return ["Plugin off", "off", "The plugin is disabled, so the description is not in a session"];
    return ["Every session", "every", "Its description is in every session"];
  }
  if (n.k === "file") {
    if (n.load === "called") return ["When called", "called", "Read when the skill is called"];
    if (n.load === "opened") return ["When pointed to", "opened", "Read when the skill points to it"];
    return ["Script or asset", "file", "Not read as instructions"];
  }
  if (n.k === "source") {
    if (n.kind === "profile plugin dir") return ["Profile: " + (n.profiles || []).join(", "), "opened", "Loaded by the launch profile " + (n.profiles || []).join(", ")];
    if (n.kind === "plugin") return n.enabled ? ["Enabled", "every", "The plugin is enabled"] : ["Disabled", "off", "The plugin is installed and disabled"];
  }
  return null;
}
const sizeText = (n) => {
  if (n.kb === undefined || (n.k !== "file" && n.k !== "skill")) return "";
  if (n.b !== undefined && n.b < 1024) return n.b + " B";  // a small file is not "0 KB"
  return n.kb === 0 ? "under 0.1 KB" : n.kb + " KB";
};
// **bold** and `code` in a row's text are shown as bold and code, built as elements, never as markup.
const inline = (text) => text.split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/).map((p) => (p.length > 4 && p.startsWith("**") ? el("b", {}, p.slice(2, -2)) : p.length > 2 && p.startsWith("`") ? el("code", {}, p.slice(1, -1)) : p));
const kindWord = (n) => (n.k === "source" ? SOURCE_WORD[n.kind] || "Source" : KIND[n.k][1]);

function terms() { return SK.q.toLowerCase().split(/\s+/).filter(Boolean); }
function hl(text, words) {
  if (!words.length) return [text];
  const re = new RegExp("(" + words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|") + ")", "ig");
  return text.split(re).map((part, i) => (i % 2 ? el("mark", {}, part) : part));
}
const tag = (r) => (r ? el("span", { class: "sk-tag sk-" + r[1], title: r[2] }, r[0]) : null);

function rowEl(n, searching, words, stop) {
  const kids = n.c.length > 0, isOpen = searching ? kids : SK.open.has(n.id);
  const k = KIND[n.k];
  const tog = el("span", { class: "sk-chev" + (kids ? "" : " none"), "data-t": "1" }, kids ? sicon(isOpen ? "chevron-down" : "chevron-right") : null);
  const name = el("span", { class: "sk-t" }, ...hl(n.t, words));
  const nm = el("div", { class: "sk-nm", style: "--d:" + n.d }, tog, sicon(k[0], "sk-ic"), name, n.k === "source" && n.version ? el("span", { class: "sk-ver" }, n.version.slice(0, 12)) : null);
  const row = el("div", { class: "sk-row k-" + n.k + (SK.sel === n ? " sel" : ""), role: "treeitem", "data-id": n.id, "aria-level": n.d + 1, "aria-selected": SK.sel === n ? "true" : "false", "aria-expanded": kids ? String(isOpen) : null, tabindex: n === stop ? "0" : "-1" },
    nm, el("div", { class: "sk-kind" }, el("span", { class: "w" }, kindWord(n))), el("div", { class: "sk-read" }, tag(readTag(n))),
    el("div", { class: "sk-num" }, sizeText(n)), el("div", { class: "sk-num" }, kids ? String(total(n)) : ""));
  return row;
}

function visibleRows() {
  const words = terms();
  if (words.length) {
    const hit = new Set();
    let n = 0;
    for (const x of SK.nodes) {
      if (words.every((w) => x.hay.includes(w))) { n++; for (let a = x; a; a = a.p) hit.add(a); }
    }
    const out = [];
    const walk = (list) => { for (const x of list) { if (!hit.has(x)) continue; out.push(x); if (out.length > SHOWN_MAX) return; walk(x.c); } };
    walk(SK.data.machines);
    return { rows: out, searching: true, matches: n, words };
  }
  const out = [];
  const walk = (list) => { for (const x of list) { out.push(x); if (SK.open.has(x.id)) walk(x.c); } };
  walk(SK.data.machines);
  return { rows: out, searching: false, matches: 0, words };
}

function renderTree() {
  const tree = document.getElementById("sk-tree");
  if (!SK.data) return;
  const v = visibleRows();
  const head = el("div", { class: "sk-row sk-head", role: "presentation" }, el("div", {}, "Name"), el("div", { class: "sk-kind" }, el("span", { class: "w" }, "Kind")),
    el("div", {}, "Read"), el("div", { class: "sk-num" }, "Size"), el("div", { class: "sk-num" }, "Inside"));
  const shown = v.rows.slice(0, SHOWN_MAX);
  const stop = shown.includes(SK.sel) ? SK.sel : shown[0];
  const rows = shown.map((n) => rowEl(n, v.searching, v.words, stop));
  if (!rows.length) rows.push(el("div", { class: "tt-empty" }, v.searching ? "Nothing matches." : "No skills found."));
  if (v.rows.length > SHOWN_MAX) rows.push(el("div", { class: "sk-more dim" }, "Showing the first " + SHOWN_MAX + " rows: narrow the search."));
  const keep = tree.scrollTop;
  tree.replaceChildren(head, ...rows);
  tree.scrollTop = keep;
  document.getElementById("sk-stat").textContent = v.searching ? v.matches + (v.matches === 1 ? " match" : " matches") : skillCount() + " skills, " + SK.nodes.length + " rows";
}

function focusRow(id) {
  const r = [...document.querySelectorAll("#sk-tree .sk-row[data-id]")].find((x) => x.dataset.id === id);
  if (r) { r.focus(); r.scrollIntoView({ block: "nearest" }); }
  return r;
}

// The full text of a row, for the reading pane and for a question about it.
function textOf(n) {
  if (n.k === "skill") {
    const md = n.c.find((f) => f.t === "SKILL.md");
    return [n.x, md ? textOf(md) : "", "Files: " + n.c.map((f) => f.t).join(", ")].filter(Boolean).join("\n\n");
  }
  const own = n.k === "sec" ? "# " + n.t : n.x || "";
  return [own, ...n.c.map(textOf)].filter(Boolean).join("\n");
}
const skillOf = (n) => { for (let a = n; a; a = a.p) if (a.k === "skill") return a; return null; };

// Whether a skill's description is in a session, which readTag already knows: the heading must not say it is when it is not.
function descHeading(n) {
  const r = readTag(n);
  if (r && r[1] === "typed") return "Description, not in a session: the skill runs only when typed";
  if (r && r[1] === "off") return "Description, not in a session: the plugin is off";
  return "Description, the line every session sees";
}

// Compare machines: the same skill or source (matched by name) on every other machine, and for a machine what only one side has.
const machineOf = (n) => { let a = n; while (a.p) a = a.p; return a; };
const rowsOf = (n) => total(n);
const sameThing = (a, b) => (a.k === "source" ? a.version === b.version && rowsOf(a) === rowsOf(b) : a.x === b.x && a.kb === b.kb && rowsOf(a) === rowsOf(b));
const twinKey = (n) => (n.k === "skill" ? n.p.t + "/" + n.t : n.t);
function skillMap(m) {
  const out = new Map();
  for (const src of m.c) for (const sk of src.c) out.set(src.t + "/" + sk.t, sk);
  return out;
}
function nameList(keys) {
  if (!keys.length) return "";
  const shown = keys.slice(0, 40).join(", ");
  return keys.length > 40 ? shown + " and " + (keys.length - 40) + " more" : shown;
}
function compareFacts(n) {
  const ms = SK.data.machines, me = machineOf(n);
  if (ms.length < 2) return [];
  const out = [];
  for (const o of ms) {
    if (o === me) continue;
    if (n.k === "machine") {
      const mine = skillMap(me), theirs = skillMap(o);
      const only = [...mine.keys()].filter((k) => !theirs.has(k));
      const they = [...theirs.keys()].filter((k) => !mine.has(k));
      const diff = [...mine].filter(([k, sk]) => theirs.has(k) && !sameThing(sk, theirs.get(k))).map(([k]) => k);
      if (!only.length && !they.length && !diff.length) out.push(...fact("Against " + o.t, "The same skills"));
      out.push(...fact("Only here, not on " + o.t, nameList(only)), ...fact("Only on " + o.t, nameList(they)), ...fact("Differs on " + o.t, nameList(diff)));
    } else if (n.k === "source" || n.k === "skill") {
      let twin = null;
      const key = twinKey(n);
      if (n.k === "source") twin = o.c.find((x) => twinKey(x) === key);
      else { const src = o.c.find((x) => x.t === n.p.t); twin = src && src.c.find((x) => x.t === n.t); }
      out.push(...fact("On " + o.t, !twin ? "Not there" : sameThing(n, twin) ? "The same" : "Differs: " + rowsOf(n) + " rows on " + me.t + ", " + rowsOf(twin) + " on " + o.t + (n.k === "source" && n.version !== twin.version ? " (version " + (n.version || "none") + " on " + me.t + ", " + (twin.version || "none") + " on " + o.t + ")" : "")));
    }
  }
  return out;
}

function fact(label, value) { return value ? [el("dt", {}, label), el("dd", {}, value)] : []; }

function askBox(n) {
  const text = textOf(n).slice(0, ASK_TEXT_MAX);
  const input = el("input", { type: "text", class: "sk-ask-q", placeholder: "Ask about this row", "aria-label": "Ask Claude about this row", autocomplete: "off", disabled: !text });
  const out = el("div", { class: "sk-answer", role: "status", "aria-live": "polite" });
  const send = el("button", { type: "submit", class: "act primary ic-btn", disabled: !text }, sicon("send"), el("span", { class: "w" }, "Ask"));
  const prior = SK.asked.get(n.id);
  const show = (q, a, bad) => { out.className = "sk-answer" + (bad ? " bad" : ""); out.replaceChildren(el("div", { class: "dim sk-q" }, q), el("div", { class: "sk-a" }, a)); };
  if (prior) show(prior.q, prior.a, prior.bad);
  const form = el("form", { class: "sk-ask" }, el("div", { class: "sk-ask-line" }, input, send), out);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = input.value.trim();
    if (!q) return;
    send.disabled = true; input.disabled = true;
    out.className = "sk-answer"; out.textContent = "Asking…";
    const sk = skillOf(n);
    try {
      const d = await post("/api/skills/ask", { question: q, path: n.trail, text, description: sk ? sk.x : "" });
      SK.asked.set(n.id, { q, a: d.answer });
      show(q, d.answer);
    } catch (err) { SK.asked.set(n.id, { q, a: err.message, bad: true }); show(q, err.message, true); }
    finally { send.disabled = false; input.disabled = false; }
  });
  return el("div", { class: "sk-ask-box" }, el("h4", {}, "Ask Claude"), form);
}

function detailNodes(n) {
  const r = readTag(n);
  const text = n.k === "skill" ? n.x || "(no description)" : n.x;
  const body = text ? (n.k === "code" || n.k === "table" ? el("pre", { class: "sk-body code" }, text) : el("div", { class: "sk-body" }, ...inline(text))) : null;
  const kids = n.c.length
    ? el("div", { class: "sk-kids" }, el("h4", {}, "Inside, " + n.c.length),
      ...n.c.slice(0, 200).map((c) => el("button", { type: "button", class: "sk-kid", "data-id": c.id }, sicon(KIND[c.k][0], "sk-ic"), el("span", { class: "sk-kt" }, c.t), el("span", { class: "sk-kk dim" }, c.c.length ? String(total(c)) : ""))),
      n.c.length > 200 ? el("div", { class: "dim" }, "and " + (n.c.length - 200) + " more") : null)
    : null;
  const facts = [];
  if (n.k === "machine") facts.push(...fact("Skills", String(n.c.reduce((a, s) => a + s.c.length, 0))), ...fact("Read", n.as_of ? new Date(n.as_of * 1000).toLocaleString() : ""));
  if (n.k === "source") {
    facts.push(...fact("Kind", SOURCE_WORD[n.kind] || n.kind), ...fact("Folder", n.path ? el("code", {}, n.path) : ""), ...fact("Marketplace", n.sub),
      ...fact("Version", n.version), ...fact("Scope", n.scope), ...fact("Profiles", (n.profiles || []).join(", ")),
      ...fact("Installed", n.versions > 1 ? n.versions + " versions, this one is in use" : ""));
  }
  if (n.k === "skill" || n.k === "file") facts.push(...fact("Path", n.path ? el("code", {}, n.path) : ""));
  if (n.k === "skill" && n.hidden) facts.push(...fact("Not listed", n.hidden + " more files are not listed: only the first " + n.c.length + " are"));
  if (n.k === "machine" || n.k === "source" || n.k === "skill") facts.push(...compareFacts(n));
  return [
    el("div", { class: "sk-crumb" }, ...n.trail.slice(0, -1).map((p) => el("span", {}, p))),
    el("h2", {}, el("span", { class: "sk-kindic" }, sicon(KIND[n.k][0])), n.t),
    el("div", { class: "sk-tags" }, el("span", { class: "sk-tag sk-opened" }, kindWord(n)), tag(r), sizeText(n) ? el("span", { class: "sk-tag sk-opened" }, sizeText(n)) : null),
    facts.length ? el("dl", { class: "tt-facts sk-facts" }, ...facts) : null,
    n.k === "skill" ? el("h4", {}, descHeading(n)) : null,
    body, kids, askBox(n),
  ];
}

function renderPane() {
  const n = SK.sel;
  const pane = document.getElementById("sk-pane");
  if (!n) { pane.replaceChildren(el("div", { class: "tt-empty" }, "Pick a row to read it here.")); return; }
  if (narrow()) { openCard(n); return; }
  pane.replaceChildren(...detailNodes(n).filter(Boolean));
  pane.scrollTop = 0;
}

function openCard(n) {
  const dlg = document.getElementById("sk-card");
  const close = el("button", { type: "button", class: "act ic-btn", "aria-label": "Back" }, sicon("arrow-left"), el("span", {}, "Back"));
  close.addEventListener("click", () => dlg.close());
  dlg.replaceChildren(el("div", { class: "sk-card-head" }, close), ...detailNodes(n).filter(Boolean));
  dlg.scrollTop = 0;
  if (!dlg.open) dlg.showModal();
  close.focus();
}

function select(n, reveal) {
  if (reveal) { for (let a = n.p; a; a = a.p) SK.open.add(a.id); saveOpen(); }
  SK.sel = n;
  try { localStorage.setItem("fleet-skills-sel", n.id); } catch (e) { /* private mode */ }
  renderTree();
  renderPane();
  if (reveal) focusRowSoft(n.id);
}
function focusRowSoft(id) {
  const r = [...document.querySelectorAll("#sk-tree .sk-row[data-id]")].find((x) => x.dataset.id === id);
  if (r) r.scrollIntoView({ block: "center" });
}

function toggle(n) {
  if (SK.open.has(n.id)) SK.open.delete(n.id); else SK.open.add(n.id);
  saveOpen();
  renderTree();
  focusRow(n.id);
}

function onTreeClick(e) {
  const r = e.target.closest(".sk-row[data-id]");
  if (!r) return;
  const n = SK.byId.get(r.dataset.id);
  if (!n) return;
  if (e.target.closest("[data-t]") && n.c.length && !SK.q) { toggle(n); return; }
  SK.from = r;
  if (n.c.length && !SK.q && !narrow()) { if (SK.open.has(n.id) && SK.sel === n) SK.open.delete(n.id); else SK.open.add(n.id); saveOpen(); }
  select(n, false);
  focusRow(n.id);
}

function onTreeKey(e) {
  const r = e.target.closest(".sk-row[data-id]");
  if (!r) return;
  const n = SK.byId.get(r.dataset.id);
  const rows = [...document.querySelectorAll("#sk-tree .sk-row[data-id]")];
  const at = rows.indexOf(r);
  const go = (x) => { if (x) { e.preventDefault(); x.focus(); } };
  if (e.key === "ArrowDown") go(rows[at + 1]);
  else if (e.key === "ArrowUp") go(rows[at - 1]);
  else if (e.key === "Home") go(rows[0]);
  else if (e.key === "End") go(rows[rows.length - 1]);
  else if (e.key === "ArrowRight" && n.c.length && !SK.q) { e.preventDefault(); if (!SK.open.has(n.id)) toggle(n); else go(rows[at + 1]); }
  else if (e.key === "ArrowLeft" && !SK.q) { e.preventDefault(); if (SK.open.has(n.id)) toggle(n); else if (n.p) focusRow(n.p.id); }
  else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); r.click(); }
}

function renderNotices() {
  const box = document.getElementById("sk-notices");
  box.replaceChildren(...((SK.data && SK.data.notices) || []).map((x) => el("div", { class: "notice" }, x.text)));
}

function prepare(data) {
  SK.nodes = []; SK.byId = new Map();
  index(data.machines, null, 0);
  SK.data = data;
  SK.sel = SK.sel ? SK.byId.get(SK.sel.id) || null : null;
  if (!SK.sel && storedSel) {  // after a reload: the row that was selected, with its parents open
    SK.sel = SK.byId.get(storedSel) || null;
    storedSel = "";
    for (let a = SK.sel && SK.sel.p; a; a = a.p) SK.open.add(a.id);
    if (SK.sel) saveOpen();
  }
  if (!storedOpen) {  // first visit: machines and sources open
    for (const n of SK.nodes) if (n.k === "machine" || n.k === "source") SK.open.add(n.id);
    storedOpen = true; saveOpen();
  }
}

async function loadSkills(fresh) {
  if (SK.loading || (SK.data && !fresh)) return;
  SK.loading = true;
  const btn = document.getElementById("sk-refresh");
  btn.disabled = true;
  if (!SK.data) document.getElementById("sk-stat").textContent = "Reading every machine…";
  try {
    const data = await getJSON("/api/skills" + (fresh ? "?fresh=1" : ""));
    prepare(data);
    renderNotices(); renderTree();
    if (!narrow()) renderPane();
    if (SK.sel && !narrow()) focusRowSoft(SK.sel.id);
    document.getElementById("n-skills").replaceChildren(el("span", { class: "n" }, String(skillCount())));
    if (fresh) skmsg("Read again from every machine.");
  } catch (e) {
    skmsg("Cannot read the skills: " + e.message, true);
    if (!SK.data) document.getElementById("sk-stat").textContent = "";
  } finally {
    SK.loading = false;
    btn.disabled = false;
  }
}

function initSkills() {
  const tree = document.getElementById("sk-tree"), dlg = document.getElementById("sk-card");
  tree.addEventListener("click", onTreeClick);
  tree.addEventListener("keydown", onTreeKey);
  const pick = (e) => {
    const k = e.target.closest(".sk-kid");
    if (!k) return;
    const n = SK.byId.get(k.dataset.id);
    if (n) select(n, true);
  };
  document.getElementById("sk-pane").addEventListener("click", pick);
  dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); else pick(e); });
  dlg.addEventListener("close", () => { if (SK.sel && SK.from && SK.from.isConnected) SK.from.focus(); });
  const q = document.getElementById("sk-q");
  let timer;
  q.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => { SK.q = q.value.trim(); renderTree(); }, 150); });
  document.getElementById("sk-bar").addEventListener("submit", (e) => e.preventDefault());
  const openAll = document.getElementById("sk-open"), closeAll = document.getElementById("sk-close"), refresh = document.getElementById("sk-refresh");
  openAll.replaceChildren(sicon("chevrons-up-down"), el("span", { class: "w" }, "Open skills")); openAll.title = "Open every machine, source and skill";
  closeAll.replaceChildren(sicon("chevrons-down-up"), el("span", { class: "w" }, "Close all")); closeAll.title = "Close every row";
  refresh.replaceChildren(sicon("refresh-cw"), el("span", { class: "w" }, "Refresh")); refresh.title = "Read every machine again";
  openAll.addEventListener("click", () => { if (!SK.data) return; for (const n of SK.nodes) if (n.k === "machine" || n.k === "source" || n.k === "skill") SK.open.add(n.id); saveOpen(); renderTree(); });
  closeAll.addEventListener("click", () => { SK.open.clear(); saveOpen(); renderTree(); });
  refresh.addEventListener("click", () => loadSkills(true));
  if (currentView() === "skills") loadSkills();
}
window.loadSkills = loadSkills;  // app.js opens the tab through it
initSkills();
})();
