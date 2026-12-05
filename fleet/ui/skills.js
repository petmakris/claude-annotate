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
  "save": [["path", { d: "M15.2 3a2 2 0 0 1 1.4.6l3.8 3.8a2 2 0 0 1 .6 1.4V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z" }], ["path", { d: "M17 21v-7a1 1 0 0 0-1-1H8a1 1 0 0 0-1 1v7" }], ["path", { d: "M7 3v4a1 1 0 0 0 1 1h7" }]],
  "undo-2": [["path", { d: "M9 14 4 9l5-5" }], ["path", { d: "M4 9h10.5a5.5 5.5 0 0 1 5.5 5.5a5.5 5.5 0 0 1-5.5 5.5H11" }]],
  "upload": [["path", { d: "M12 3v12" }], ["path", { d: "m17 8-5-5-5 5" }], ["path", { d: "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" }]],
  "git-commit-horizontal": [["circle", { cx: "12", cy: "12", r: "3" }], ["path", { d: "M3 12h6" }], ["path", { d: "M15 12h6" }]],
  "package": [["path", { d: "M11 21.73a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73z" }], ["path", { d: "M12 22V12" }], ["path", { d: "m3.3 7 7.703 4.734a2 2 0 0 0 1.994 0L20.7 7" }], ["path", { d: "m7.5 4.27 9 5.15" }]],
});

const KIND = {  // node kind -> icon, word
  machine: ["monitor", "Machine"], source: ["package", "Source"], skill: ["zap", "Skill"], file: ["file-text", "File"],
  sec: ["align-left", "Section"], rule: ["circle-dot", "Rule"], para: ["align-left", "Text"], table: ["table", "Table"],
  row: ["minus", "Row"], code: ["code", "Code"],
};
const SOURCE_WORD = { "plugin": "Plugin", "profile plugin dir": "Profile dir", "user skills": "User skills", "project skills": "Project skills" };
const SHOWN_MAX = 1500;
const ASK_TEXT_MAX = 16000;
const SK = { data: null, nodes: [], byId: new Map(), open: new Set(), sel: null, q: "", loading: false, asked: new Map(), from: null,
  acct: "", launch: "default", pending: new Map(), prev: new Map(), prevBusy: false, said: null, edit: null };
const stored = (k, d) => { try { return localStorage.getItem(k) || d; } catch (e) { return d; } };
SK.acct = stored("fleet-skills-acct", "");
SK.launch = stored("fleet-skills-launch", "default");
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

// ---- accounts, modes and cost: the numbers come from the machine's scan (fleet_skills.py), never from the page.
const MODE_WORD = { on: "Loads by itself", name: "Name only", typed: "Typed only", off: "Off" };
const MODE_TAG = { on: ["Every session", "every", "Its description is in every session"], name: ["Name only", "name", "Only its name is in every session"],
  typed: ["Typed only", "typed", "Runs only when typed: its description is not in the session"], off: ["Off", "off", "Not in the session and not in the / menu"] };
const fmtTok = (n) => (n >= 1000 ? (n / 1000).toFixed(1) + "k" : String(n));
const isPlugin = (src) => src.kind === "plugin" || src.kind === "profile plugin dir";
const cfgOf = (m) => (m.configs || []).find((c) => c.name === SK.acct || (c.shared || []).includes(SK.acct)) || null;
const rootOf = (n) => { let a = n; while (a.p) a = a.p; return a; };
const pkey = (m, kind, cfg, what) => [m.t, kind, cfg, what].join("|");
function sourceOn(src, cfg) {  // pending value first
  const m = rootOf(src), pv = SK.pending.get(pkey(m, "plugin", cfg.name, src.pid));
  return pv ? pv.ch.on : src.on[cfg.name];
}
function modeOf(sk, cfg) {
  const m = rootOf(sk), pv = SK.pending.get(pkey(m, "mode", cfg.name, sk.path));
  return pv ? pv.ch.mode : sk.mode[cfg.name];
}
const loadedBy = (src, m) => {  // is this source in the chosen launch profile's plugin folders
  const l = (m.launches || []).find((x) => x.name === SK.launch);
  return !(src.kind === "profile plugin dir" && l && !l.dirs.includes(src.key)) && !(l && src.pinned && src.pinned.includes(l.name));
};
// Tokens a row adds to every session of the chosen account, as the scan computed them, with staged changes counted.
function tokensOf(n, cfgIn) {
  const m = rootOf(n), cfg = cfgIn || cfgOf(m);
  if (!cfg) return null;
  if (n.k === "skill") {
    const src = n.p;
    if (!sourceOn(src, cfg)) return 0;
    const md = modeOf(n, cfg);
    return md === "on" ? n.tl : md === "name" ? n.tn : 0;
  }
  if (n.k === "source") {
    if (n.kind === "project skills") return null;
    if (!loadedBy(n, m)) return null;
    return n.c.reduce((a, x) => a + tokensOf(x, cfg), 0);
  }
  if (n.k === "machine") {
    const t = (m.totals || {})[cfg.name];
    return t && t[SK.launch] !== undefined ? t[SK.launch] : null;
  }
  return null;
}
const tokText = (n) => { const t = tokensOf(n); return t === null ? "" : "~" + fmtTok(t); };

// What Claude reads of a thing, and when.
function readTag(n) {
  const cfg = cfgOf(rootOf(n));
  if (n.k === "skill") {
    if (cfg && !sourceOn(n.p, cfg)) return ["Plugin off", "off", "The plugin is off for this account, so the description is not in a session"];
    if (cfg) return MODE_TAG[modeOf(n, cfg)];
    return n.typed ? MODE_TAG.typed : MODE_TAG.on;
  }
  if (n.k === "file") {
    if (n.load === "called") return ["When called", "called", "Read when the skill is called"];
    if (n.load === "opened") return ["When pointed to", "opened", "Read when the skill points to it"];
    return ["Script or asset", "file", "Not read as instructions"];
  }
  if (n.k === "source") {
    if (n.kind === "profile plugin dir") return ["Profile: " + (n.profiles || []).join(", "), "opened", "Loaded by the launch profile " + (n.profiles || []).join(", ")];
    if (n.kind === "project skills") return ["In that folder", "opened", "Listed only in sessions started in that folder"];
    if (n.kind === "user skills") return ["Your skills", "every", "Loaded in every session of the accounts that use this folder"];
    if (n.kind === "plugin") return cfg ? (sourceOn(n, cfg) ? ["Enabled", "every", "The plugin is enabled for this account"] : ["Disabled", "off", "The plugin is installed and disabled for this account"]) : null;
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
    el("div", { class: "sk-num sk-tok", title: n.k === "skill" ? "Estimated tokens this adds to every session" : "" }, tokText(n)), el("div", { class: "sk-mode-cell" }, modeSelect(n, "sk-mode")),
    el("div", { class: "sk-num" }, sizeText(n)), el("div", { class: "sk-num" }, kids ? String(total(n)) : ""));
  if (pendingOn(n)) row.classList.add("pending");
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

// ---- staged changes: nothing is written until the review has been confirmed (POST /api/skills/op, fleet_skills_ctl.py)
function pendingOn(n) {
  const m = rootOf(n);
  for (const v of SK.pending.values()) {
    if (v.m !== m.t) continue;
    const c = v.ch;
    if (n.k === "source" && c.id === n.pid) return true;
    if (n.k === "skill" && (c.skill === n.path || (c.kind === "file" && n.c.some((f) => f.path === c.path)))) return true;
    if (n.k === "file" && c.path === n.path) return true;
  }
  return false;
}
function modeOptions(s) {
  const src = s.p;
  if (isPlugin(src)) return src.ro ? { locked: "Installed copy of a plugin: Claude Code cannot switch one skill of a plugin (skillOverrides skips plugin skills), and the copy is replaced on update. Turn the plugin off instead. " + src.ro } : { opts: ["on", "typed"] };
  return { opts: ["on", "name", "typed", "off"].filter((o) => !(s.typed && src.ro && (o === "on" || o === "name"))) };
}
function modeSelect(n, cls, cfgIn) {
  const m = rootOf(n), cfg = cfgIn || cfgOf(m);
  if (!cfg || (n.k !== "skill" && !(n.k === "source" && n.kind === "plugin") && !(n.k === "source" && n.kind === "profile plugin dir"))) return null;
  let opts, val, locked = "", orig;
  if (n.k === "source") {
    opts = [["on", "On"], ["off", "Off"]]; val = sourceOn(n, cfg) ? "on" : "off"; orig = n.on[cfg.name] ? "on" : "off";
  } else {
    const mo = modeOptions(n);
    locked = mo.locked || "";
    val = modeOf(n, cfg); orig = n.mode[cfg.name];
    opts = (mo.opts || [val]).map((o) => [o, MODE_WORD[o]]);
    if (!opts.some((o) => o[0] === val)) opts.unshift([val, MODE_WORD[val]]);
  }
  const sel = el("select", { class: cls + (val !== orig ? " changed" : ""), "aria-label": (n.k === "source" ? "Plugin " : "Skill ") + n.t + " for " + cfg.name, disabled: !!locked, title: locked || (val !== orig ? "Staged: " + (MODE_WORD[val] || val) : "") },
    ...opts.map((o) => el("option", { value: o[0], selected: o[0] === val }, o[1])));
  sel.addEventListener("click", (e) => e.stopPropagation());
  sel.addEventListener("keydown", (e) => e.stopPropagation());
  sel.addEventListener("change", () => (n.k === "source" ? stagePlugin(n, cfg, sel.value === "on") : stageMode(n, cfg, sel.value)));
  return sel;
}
function stagePlugin(src, cfg, on) {
  const m = rootOf(src), key = pkey(m, "plugin", cfg.name, src.pid);
  if (src.on[cfg.name] === on) SK.pending.delete(key);
  else SK.pending.set(key, { m: m.t, ch: { kind: "plugin", cfg: cfg.name, id: src.pid, on } });
  changed();
}
function stageMode(sk, cfg, mode) {
  const m = rootOf(sk), key = pkey(m, "mode", cfg.name, sk.path);
  if (sk.mode[cfg.name] === mode) SK.pending.delete(key);
  else SK.pending.set(key, { m: m.t, ch: { kind: "mode", cfg: cfg.name, skill: sk.path, mode } });
  changed();
}
function stageText(n, ch) {
  const m = rootOf(n), key = pkey(m, ch.kind, "", ch.path || ch.skill);
  SK.pending.set(key, { m: m.t, ch });
  SK.edit = null;
  changed();
}
function unstage(n) {
  const m = rootOf(n);
  for (const [k, v] of [...SK.pending]) if (v.m === m.t && (v.ch.skill === n.path || v.ch.path === n.path || v.ch.id === n.pid) && (v.ch.kind === "file" || v.ch.kind === "description")) SK.pending.delete(k);
  changed();
}
function changed() {
  renderTree(); refreshPane(); renderPend();
  SK.prev = new Map();
  clearTimeout(changed.t);
  if (SK.pending.size) changed.t = setTimeout(runPreview, 200);
}
function groupPending() {
  const by = new Map();
  for (const v of SK.pending.values()) { if (!by.has(v.m)) by.set(v.m, []); by.get(v.m).push(v.ch); }
  return by;
}
let prevRun = 0;
async function runPreview() {
  const run = ++prevRun, by = groupPending(), got = new Map();
  SK.prevBusy = true; renderPend();
  for (const [m, changes] of by) {
    try { got.set(m, { d: await post("/api/skills/op", { machine: m, op: "preview", changes }) }); } catch (e) { got.set(m, { err: e.message }); }
  }
  if (run !== prevRun) return;
  SK.prev = got; SK.prevBusy = false; renderPend();
  const rv = document.getElementById("sk-review");
  if (rv.open) renderReview();
}
const delta = (a, b) => (b === a ? "no change" : (b < a ? "−" : "+") + fmtTok(Math.abs(b - a)));
function costLine(d, cfgName) {
  const c = d.cost && d.cost[cfgName] && d.cost[cfgName][SK.launch];
  return c ? "~" + fmtTok(c[0]) + " → ~" + fmtTok(c[1]) + " (" + delta(c[0], c[1]) + ")" : "no change";
}
function renderPend() {
  const box = document.getElementById("sk-pend");
  if (!SK.pending.size) { box.hidden = true; box.replaceChildren(); return; }
  box.hidden = false;
  const lines = [];
  const by = groupPending();
  for (const m of by.keys()) {
    const node = SK.data.machines.find((x) => x.t === m), cfg = node && cfgOf(node), pv = SK.prev.get(m);
    let text = "working out the cost…", bad = false;
    if (pv && pv.err) { text = pv.err; bad = true; }
    else if (pv && cfg) text = "every session of " + cfg.name + ": " + costLine(pv.d, cfg.name);
    else if (pv) text = "this account is not on this machine";
    lines.push(el("span", { class: "sk-line" + (bad ? " bad" : "") }, el("b", {}, m + ": "), text));
  }
  const bad = [...SK.prev.values()].some((v) => v.err);
  const save = el("button", { type: "button", class: "act primary ic-btn", disabled: bad || SK.prev.size < by.size }, sicon("save"), el("span", {}, "Review and save"));
  save.addEventListener("click", openReview);
  const drop = el("button", { type: "button", class: "act ic-btn" }, sicon("x"), el("span", { class: "w" }, "Discard"));
  drop.title = "Drop every staged change";
  drop.addEventListener("click", () => { SK.pending.clear(); SK.edit = null; changed(); });
  box.replaceChildren(el("b", {}, SK.pending.size + (SK.pending.size === 1 ? " change staged" : " changes staged")), el("span", { class: "grow" }, ...lines), drop, save);
}
function diffBlock(text) {
  return el("div", { class: "sk-diff", role: "group", "aria-label": "Changes" }, ...text.split("\n").map((ln) => el("span", { class: ln.startsWith("+++") || ln.startsWith("---") || ln.startsWith("@@") ? "hunk" : ln[0] === "+" ? "add" : ln[0] === "-" ? "del" : "" }, ln || " ")));
}
function openReview() {
  const rv = document.getElementById("sk-review");
  renderReview();
  if (!rv.open) rv.showModal();
}
function renderReview() {
  const rv = document.getElementById("sk-review");
  const by = groupPending(), kids = [el("h2", {}, "Review before saving")];
  let ready = SK.prev.size === by.size && ![...SK.prev.values()].some((v) => v.err);
  for (const m of by.keys()) {
    const pv = SK.prev.get(m);
    kids.push(el("h4", {}, "Machine " + m));
    if (!pv) { kids.push(el("div", { class: "dim" }, "Working out what each change writes…")); continue; }
    if (pv.err) { kids.push(el("div", { class: "sk-warn" }, pv.err)); continue; }
    const d = pv.d;
    kids.push(el("ul", {}, ...d.items.map((i) => el("li", {}, i.label))));
    const cfgs = Object.keys(d.cost || {});
    if (cfgs.length) {
      const ls = [...new Set(cfgs.flatMap((c) => Object.keys(d.cost[c])))];
      kids.push(el("h4", {}, "What every session adds, estimated tokens"),
        el("table", { class: "sk-tot" }, el("tr", {}, el("th", {}, "Account"), ...ls.map((l) => el("th", {}, l))),
          ...cfgs.map((c) => el("tr", {}, el("td", {}, c), ...ls.map((l) => el("td", {}, d.cost[c][l] ? fmtTok(d.cost[c][l][0]) + " → " + fmtTok(d.cost[c][l][1]) : "–"))))));
    } else kids.push(el("div", { class: "dim" }, "No change to what every session adds."));
    for (const w of d.warnings) kids.push(el("div", { class: "sk-warn" }, w));
    for (const f of d.settings) kids.push(el("h4", {}, "Setting file " + f.path), diffBlock(f.diff));
    for (const f of d.files) kids.push(el("h4", {}, "File " + f.path + (f.repo ? ", in the git checkout " + f.repo + " (" + f.branch + ")" : ", not in a git checkout")), diffBlock(f.diff));
  }
  const cancel = el("button", { type: "button", class: "act ic-btn" }, sicon("arrow-left"), el("span", {}, "Back"));
  cancel.addEventListener("click", () => rv.close());
  const go = el("button", { type: "button", class: "act primary ic-btn", disabled: !ready }, sicon("save"), el("span", {}, "Save"));
  go.addEventListener("click", () => applyAll(go, rv));
  kids.push(el("div", { class: "sk-msgbox", id: "sk-rv-msg", role: "status" }), el("div", { class: "row" }, cancel, go));
  rv.replaceChildren(...kids);
}
async function applyAll(btn, rv) {
  btn.disabled = true;
  const msg = document.getElementById("sk-rv-msg"), by = groupPending(), said = [];
  for (const [m, changes] of by) {
    try {
      const r = await post("/api/skills/op", { machine: m, op: "apply", changes, token: SK.prev.get(m).d.token });
      said.push({ m, r });
      for (const k of [...SK.pending.keys()]) if (SK.pending.get(k).m === m) SK.pending.delete(k);
    } catch (e) {
      msg.replaceChildren(el("div", { class: "sk-warn" }, m + ": " + e.message));
      if (said.length) SK.said = said;
      btn.disabled = false;
      return;
    }
  }
  SK.said = said; SK.prev = new Map(); SK.edit = null;
  rv.close(); renderPend();
  await loadSkills(true);
}
const clock = (t) => new Date(t * 1000).toLocaleTimeString();
function renderDone() {
  const box = document.getElementById("sk-done");
  const rows = [];
  for (const x of SK.said || []) {
    const ok = x.r.all_ok;
    rows.push(el("div", { class: "sk-lastrow" }, el("b", {}, "Saved on " + x.m + ". "), "Read back from disk at " + clock(x.r.read_at) + ": " + x.r.confirmed.filter((c) => c.ok).length + " of " + x.r.confirmed.length + " confirmed" + (ok ? "." : ", the rest differ."),
      " Running sessions keep their old list until /reload-plugins or a new session."));
  }
  for (const m of SK.data ? SK.data.machines : []) if (m.last) rows.push(lastRow(m));
  box.hidden = !rows.length;
  box.className = "sk-done" + ((SK.said || []).some((x) => !x.r.all_ok) ? " bad" : "");
  box.replaceChildren(...rows);
}
function lastRow(m) {
  const l = m.last;
  const undo = el("button", { type: "button", class: "act ic-btn" }, sicon("undo-2"), el("span", { class: "w" }, "Undo"));
  undo.title = "Put back what this change wrote";
  undo.addEventListener("click", async () => {
    undo.disabled = true;
    try {
      const r = await post("/api/skills/op", { machine: m.t, op: "undo", id: l.id });
      SK.said = [{ m: m.t, r: { all_ok: r.confirmed.every((c) => c.ok), read_at: r.read_at, confirmed: r.confirmed } }];
      await loadSkills(true);
      skmsg("Undone on " + m.t + ": " + r.label);
    } catch (e) { skmsg(e.message, true); undo.disabled = false; }
  });
  const can = (l.files || []).filter((f) => f.repo && f.clean_before && !f.committed);
  const done = (l.files || []).filter((f) => f.committed);
  const kids = [el("span", { class: "grow" }, el("b", {}, m.t + ", last change " + clock(l.at) + ": "), l.label), undo];
  if (can.length) {
    const input = el("input", { type: "text", class: "sk-msgline", value: ("skills: " + l.label).slice(0, 120), "aria-label": "Commit message, one line", maxlength: "200" });
    const mk = (push) => {
      const b = el("button", { type: "button", class: "act ic-btn" }, sicon(push ? "upload" : "git-commit-horizontal"), el("span", { class: "w" }, push ? "Commit and push" : "Commit"));
      b.title = (push ? "Commit and push " : "Commit ") + can.map((f) => f.shown).join(", ") + " only";
      b.addEventListener("click", async () => {
        b.disabled = true;
        try {
          const r = await post("/api/skills/op", { machine: m.t, op: "commit", id: l.id, message: input.value, push });
          await loadSkills(true);
          skmsg("Committed " + r.commits.map((c) => c.commit + " in " + c.repo + (c.pushed ? ", pushed" : c.push_error ? ", push failed: " + c.push_error : "")).join("; "), r.commits.some((c) => c.push_error));
        } catch (e) { skmsg(e.message, true); b.disabled = false; }
      });
      return b;
    };
    kids.push(input, mk(false), mk(true));
  } else if (done.length) kids.push(el("span", { class: "dim" }, "Committed " + done[0].committed + " in " + done[0].repo));
  else if ((l.files || []).length) kids.push(el("span", { class: "dim" }, "Left uncommitted: its file already had other changes, or is outside git."));
  return el("div", { class: "sk-lastrow sk-lastflex" }, ...kids);
}

function renderTree() {
  const tree = document.getElementById("sk-tree");
  if (!SK.data) return;
  const v = visibleRows();
  const head = el("div", { class: "sk-row sk-head", role: "presentation" }, el("div", {}, "Name"), el("div", { class: "sk-kind" }, el("span", { class: "w" }, "Kind")),
    el("div", {}, "Read"), el("div", { class: "sk-num sk-tok-h", title: "Estimated tokens added to every session of the chosen account" }, "Tokens"), el("div", { class: "sk-mode-h" }, "Mode"),
    el("div", { class: "sk-num" }, "Size"), el("div", { class: "sk-num" }, "Inside"));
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
  if (r && r[1] === "off") return "Description, not in a session: the plugin is off or the skill is off";
  if (r && r[1] === "name") return "Description, not in a session: only the name is";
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

function stagedText(n) {
  const m = rootOf(n);
  for (const v of SK.pending.values()) if (v.m === m.t && v.ch.kind === "description" && v.ch.skill === n.path) return v.ch.text;
  return null;
}

// The controls of a row, for every account of its machine: this is where a switch is made on a phone.
function controlBlock(n) {
  const m = rootOf(n), out = [];
  if (n.k === "machine") {
    const ls = (n.launches || []).map((l) => l.name), cs = n.configs || [];
    if (cs.length) out.push(el("h4", {}, "What every session adds, estimated tokens"),
      el("table", { class: "sk-tot" }, el("tr", {}, el("th", {}, "Account"), ...ls.map((l) => el("th", {}, l))),
        ...cs.map((c) => el("tr", {}, el("td", {}, c.name + ((c.shared || []).length ? " (also " + c.shared.join(", ") + ")" : "")), ...ls.map((l) => el("td", {}, "~" + fmtTok((n.totals[c.name] || {})[l] || 0)))))),
      el("div", { class: "dim sk-foot" }, "One token is about 3 characters; the real count is in /context. A launch profile adds its own plugin folders."));
    return out;
  }
  if (n.k === "source" && isPlugin(n)) {
    out.push(el("h4", {}, "Plugin, per account"), el("div", { class: "sk-ctl" }, ...(m.configs || []).map((c) => acctRow(n, c))));
    if (n.ro) out.push(el("div", { class: "sk-note" }, "Read only. " + n.ro));
    if (n.pinned && n.pinned.length) out.push(el("div", { class: "sk-note" }, "The launch profile " + n.pinned.join(", ") + " switches this plugin off in its own sessions, whatever the account says."));
  } else if (n.k === "source") {
    out.push(el("div", { class: "sk-note" }, n.kind === "project skills" ? "Project skills are listed only in sessions started in that folder; each skill's mode is set by name for the account." : "These skills load in every session of the accounts that use this folder."));
    if (n.ro) out.push(el("div", { class: "sk-note" }, "Read only. " + n.ro));
  }
  if (n.k === "skill") {
    const src = n.p, mo = modeOptions(n);
    out.push(el("h4", {}, "Mode, per account"), el("div", { class: "sk-ctl" }, ...(m.configs || []).map((c) => acctRow(n, c))));
    out.push(el("dl", { class: "tt-facts sk-facts" }, ...fact("Every session", "~" + fmtTok(n.tl) + " tokens as loaded by itself, ~" + fmtTok(n.tn) + " as name only"),
      ...fact("When called", "~" + fmtTok(n.tc) + " tokens, the body of SKILL.md"), ...fact("Side files", "read only when the skill points to them")));
    if (mo.locked) out.push(el("div", { class: "sk-note" }, mo.locked));
    else if (isPlugin(src)) out.push(el("div", { class: "sk-note" }, "Loads by itself or typed only is written in this skill's SKILL.md, so it holds for every account on this machine."));
    else if (n.typed && src.ro) out.push(el("div", { class: "sk-note" }, "Typed only is written in its SKILL.md, which this page cannot change."));
  }
  return out;
}
function acctRow(n, c) {
  const cur = cfgOf(rootOf(n)) === c;
  const t = tokensOf(n, c);
  return el("div", { class: "sk-acctrow" + (cur ? " cur" : "") }, el("span", { class: "sk-t", title: (c.shared || []).length ? "Shares its settings with " + c.shared.join(", ") : "" }, c.name),
    modeSelect(n, "sk-acct-sel", c) || el("span", {}), el("span", { class: "sk-num" }, t === null ? "" : "~" + fmtTok(t)));
}

// Editing: the text of a file, or the description of a skill, in a box; Stage adds it to the changes, the review shows the diff.
function editBlock(n) {
  if (n.k !== "skill" && n.k !== "file") return null;
  const src = n.k === "skill" ? n.p : n.p.p;
  const staged = SK.pending.size && [...SK.pending.values()].find((v) => v.m === rootOf(n).t && (v.ch.path === n.path || (v.ch.kind === "description" && v.ch.skill === n.path)));
  if (src.ro) return el("div", { class: "sk-note" }, "Read only. " + src.ro);
  if (SK.edit && SK.edit.id === n.id) return SK.edit.box;
  const kids = [];
  if (staged) {
    const un = el("button", { type: "button", class: "act ic-btn" }, sicon("x"), el("span", {}, "Unstage"));
    un.addEventListener("click", () => unstage(n));
    kids.push(el("div", { class: "sk-note" }, "A change to this " + (n.k === "skill" ? "description" : "file") + " is staged. "), un);
  }
  const b = el("button", { type: "button", class: "act ic-btn" }, sicon("pencil"), el("span", {}, n.k === "skill" ? "Edit description" : "Edit file"));
  b.addEventListener("click", () => startEdit(n, src));
  kids.push(b);
  return el("div", { class: "sk-edit" }, ...kids);
}
async function startEdit(n, src) {
  const m = rootOf(n);
  const mk = (text, base, note) => {
    const ta = el("textarea", { class: n.k === "skill" ? "desc" : "", "aria-label": n.k === "skill" ? "Description" : "File text", spellcheck: "false" });
    ta.value = text;
    const stage = el("button", { type: "button", class: "act primary ic-btn" }, sicon("check"), el("span", {}, "Stage change"));
    const cancel = el("button", { type: "button", class: "act ic-btn" }, sicon("x"), el("span", {}, "Cancel"));
    cancel.addEventListener("click", () => { SK.edit = null; refreshPane(); });
    stage.addEventListener("click", () => {
      if (ta.value === text) { SK.edit = null; refreshPane(); return; }
      stageText(n, n.k === "skill" ? { kind: "description", skill: n.path, text: ta.value } : { kind: "file", path: n.path, text: ta.value, base });
    });
    const box = el("div", { class: "sk-edit" }, el("h4", {}, n.k === "skill" ? "Edit the description (a line of every session)" : "Edit " + n.path), note ? el("div", { class: "sk-note" }, note) : null, ta, el("div", { class: "row" }, stage, cancel));
    SK.edit = { id: n.id, box };
    refreshPane();
    ta.focus();
  };
  const gitNote = (d) => (d.repo ? "In the git checkout " + d.repo + " (" + d.branch + "). " + (d.dirty ? "This file already has uncommitted changes. " : "This file is clean. ") + (d.others ? d.others + " other uncommitted change" + (d.others === 1 ? "" : "s") + " in the checkout stay untouched." : "") : "Not in a git checkout.");
  try {
    const path = n.k === "skill" ? n.c.find((f) => f.t === "SKILL.md").path : n.path;
    const d = await post("/api/skills/op", { machine: m.t, op: "file", path });
    mk(n.k === "skill" ? stagedText(n) ?? n.x : d.text, d.base, gitNote(d));
  } catch (e) { skmsg(e.message, true); }
}

function detailNodes(n) {
  const r = readTag(n);
  const text = n.k === "skill" ? (stagedText(n) ?? n.x) || "(no description)" : n.x;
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
    ...controlBlock(n),
    n.k === "skill" ? el("h4", { class: "sk-deschead" }, descHeading(n)) : null,
    body, editBlock(n), kids, askBox(n),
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

function refreshPane() {
  const dlg = document.getElementById("sk-card");
  if (narrow()) { if (dlg.open && SK.sel) { const top = dlg.scrollTop; fillCard(SK.sel); dlg.scrollTop = top; } return; }
  if (SK.sel) { const pane = document.getElementById("sk-pane"), top = pane.scrollTop; pane.replaceChildren(...detailNodes(SK.sel).filter(Boolean)); pane.scrollTop = top; }
}
function fillCard(n) {
  const dlg = document.getElementById("sk-card");
  const close = el("button", { type: "button", class: "act ic-btn", "aria-label": "Back" }, sicon("arrow-left"), el("span", {}, "Back"));
  close.addEventListener("click", () => dlg.close());
  dlg.replaceChildren(el("div", { class: "sk-card-head" }, close), ...detailNodes(n).filter(Boolean));
  return close;
}
function openCard(n) {
  const dlg = document.getElementById("sk-card");
  const close = fillCard(n);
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

function fillPickers() {
  const accts = [], launches = [];
  for (const m of SK.data.machines) {
    for (const c of m.configs || []) for (const nm of [c.name, ...(c.shared || [])]) if (!accts.includes(nm)) accts.push(nm);
    for (const l of m.launches || []) if (!launches.includes(l.name)) launches.push(l.name);
  }
  if (!accts.includes(SK.acct)) SK.acct = accts[0] || "";
  if (!launches.includes(SK.launch)) SK.launch = launches[0] || "default";
  const a = document.getElementById("sk-acct"), l = document.getElementById("sk-launch");
  a.replaceChildren(...accts.map((x) => el("option", { value: x, selected: x === SK.acct }, x)));
  l.replaceChildren(...launches.map((x) => el("option", { value: x, selected: x === SK.launch }, x)));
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
    fillPickers();
    renderNotices(); renderTree(); renderDone(); renderPend();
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
  for (const [id, key, field] of [["sk-acct", "fleet-skills-acct", "acct"], ["sk-launch", "fleet-skills-launch", "launch"]]) {
    document.getElementById(id).addEventListener("change", (e) => {
      SK[field] = e.target.value;
      try { localStorage.setItem(key, e.target.value); } catch (err) { /* private mode */ }
      renderTree(); refreshPane(); renderPend();
      if (SK.pending.size) runPreview();
    });
  }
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
