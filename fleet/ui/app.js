"use strict";
// The Fleet view polls its JSON endpoints every REFRESH ms while the tab is visible. The page writes only through
// POSTs to /api/*, which the server accepts from this page only: Sessions (open, wrap up, rename, delete, ask,
// describe, search by meaning), and, as the user: add a to-do, tell or ask a member, stop or respawn one, answer or
// dismiss an item of the "For you" inbox.
// Every value reaches the page through textContent, never as markup.
const REFRESH = 5000;
const VIEWS = [{ id: "sessions", label: "Sessions" }, { id: "fleet", label: "Fleet" }, { id: "foryou", label: "For you" }, { id: "profiles", label: "Profiles" }, { id: "tools", label: "Tools" }, { id: "skills", label: "Skills" }];

function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") n.className = v; else n.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) if (c !== null && c !== undefined && c !== false) n.append(c.nodeType ? c : String(c));
  return n;
}


// Icons: Lucide 0.460.0 (ISC license), 24 px grid, stroke 2, path data copied unchanged from lucide-static. Built with createElementNS, no markup strings.
const ICONS = {
  "message-square": [["path", { d: "M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" }]],
  "message-circle-question": [["path", { d: "M7.9 20A9 9 0 1 0 4 16.1L2 22Z" }], ["path", { d: "M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3" }], ["path", { d: "M12 17h.01" }]],
  "circle-stop": [["circle", { cx: "12", cy: "12", r: "10" }], ["rect", { x: "9", y: "9", width: "6", height: "6", rx: "1" }]],
  "rotate-ccw": [["path", { d: "M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" }], ["path", { d: "M3 3v5h5" }]],
  "terminal": [["polyline", { points: "4 17 10 11 4 5" }], ["line", { x1: "12", x2: "20", y1: "19", y2: "19" }]],
  "pencil": [["path", { d: "M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z" }], ["path", { d: "m15 5 4 4" }]],
  "copy": [["rect", { width: "14", height: "14", x: "8", y: "8", rx: "2", ry: "2" }], ["path", { d: "M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" }]],
  "trash-2": [["path", { d: "M3 6h18" }], ["path", { d: "M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6" }], ["path", { d: "M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2" }], ["line", { x1: "10", x2: "10", y1: "11", y2: "17" }], ["line", { x1: "14", x2: "14", y1: "11", y2: "17" }]],
  "reply": [["polyline", { points: "9 17 4 12 9 7" }], ["path", { d: "M20 18v-2a4 4 0 0 0-4-4H4" }]],
  "x": [["path", { d: "M18 6 6 18" }], ["path", { d: "m6 6 12 12" }]],
  "check": [["path", { d: "M20 6 9 17l-5-5" }]],
};
const SVG_NS = "http:" + "//www.w3.org/2000/svg";  // an XML namespace name, not a fetched address
function icon(name) {
  const svg = document.createElementNS(SVG_NS, "svg");
  for (const [k, v] of Object.entries({ viewBox: "0 0 24 24", width: "18", height: "18", fill: "none", stroke: "currentColor", "stroke-width": "2", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true", focusable: "false" })) svg.setAttribute(k, v);
  for (const [tag, attrs] of ICONS[name]) {
    const p = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) p.setAttribute(k, v);
    svg.append(p);
  }
  return svg;
}
// A square icon button; the name is both the accessible name and the tooltip. cls: "danger-hover", "primary".
function ibtn(name, label, fn, cls) {
  const b = el("button", { type: "button", class: "ib" + (cls ? " " + cls : ""), "aria-label": label, title: label, "data-icon": name }, icon(name));
  if (fn) b.addEventListener("click", (e) => fn(b, e));
  return b;
}

function ago(t, now) {
  if (!t) return "";
  const s = Math.max(0, Math.round((now - t * 1000) / 1000));
  if (s < 60) return s + " s ago";
  if (s < 3600) return Math.floor(s / 60) + " min ago";
  if (s < 86400) return Math.floor(s / 3600) + " h ago";
  return Math.floor(s / 86400) + " d ago";
}
// Text with its http(s) links as anchors that open in a new tab; everything else stays text.
function linkify(text) {
  const out = [];
  let last = 0;
  for (const m of String(text || "").matchAll(/https?:\/\/[^\s<>"]+[^\s<>".,;:!?)\]]/g)) {
    out.push(text.slice(last, m.index), el("a", { href: m[0], target: "_blank", rel: "noopener" }, m[0]));
    last = m.index + m[0].length;
  }
  out.push(String(text || "").slice(last));
  return out;
}
const when = (t) => (t ? new Date(t * 1000).toLocaleString() : "");

function copy(text, btn) {
  const name = btn.dataset.icon, label = btn.getAttribute("aria-label");
  const flash = (ic, tip) => { btn.replaceChildren(icon(ic)); btn.title = tip; setTimeout(() => { btn.replaceChildren(icon(name)); btn.title = label; }, 1500); };
  const done = () => flash("check", "Copied");
  if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text).then(done, () => fallback());
  fallback();
  function fallback() {
    const ta = el("textarea", { readonly: true, style: "position:fixed;opacity:0" });
    ta.value = text; document.body.append(ta); ta.select();
    try { document.execCommand("copy"); done(); } catch (e) { flash("x", "Copy failed"); }
    ta.remove();
  }
}

// More Lucide 0.460.0 (ISC) icons for the views' headers, tabs and empty states.
Object.assign(ICONS, {
  "users": [["path", { d: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" }], ["circle", { cx: "9", cy: "7", r: "4" }], ["path", { d: "M22 21v-2a4 4 0 0 0-3-3.87" }], ["path", { d: "M16 3.13a4 4 0 0 1 0 7.75" }]],
  "inbox": [["polyline", { points: "22 12 16 12 14 15 10 15 8 12 2 12" }], ["path", { d: "M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z" }]],
  "history": [["path", { d: "M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" }], ["path", { d: "M3 3v5h5" }], ["path", { d: "M12 7v5l4 2" }]],
  "settings-2": [["path", { d: "M20 7h-9" }], ["path", { d: "M14 17H5" }], ["circle", { cx: "17", cy: "17", r: "3" }], ["circle", { cx: "7", cy: "7", r: "3" }]],
  "list-todo": [["rect", { x: "3", y: "5", width: "6", height: "6", rx: "1" }], ["path", { d: "m3 17 2 2 4-4" }], ["path", { d: "M13 6h8" }], ["path", { d: "M13 12h8" }], ["path", { d: "M13 18h8" }]],
  "messages-square": [["path", { d: "M14 9a2 2 0 0 1-2 2H6l-4 4V4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2z" }], ["path", { d: "M18 9h2a2 2 0 0 1 2 2v11l-4-4h-6a2 2 0 0 1-2-2v-1" }]],
  "search": [["circle", { cx: "11", cy: "11", r: "8" }], ["path", { d: "m21 21-4.3-4.3" }]],
  "plus": [["path", { d: "M5 12h14" }], ["path", { d: "M12 5v14" }]],
  "send": [["path", { d: "M14.536 21.686a.5.5 0 0 0 .937-.024l6.5-19a.496.496 0 0 0-.635-.635l-19 6.5a.5.5 0 0 0-.024.937l7.93 3.18a2 2 0 0 1 1.112 1.11z" }], ["path", { d: "m21.854 2.147-10.94 10.939" }]],
  "log-out": [["path", { d: "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" }], ["polyline", { points: "16 17 21 12 16 7" }], ["line", { x1: "21", x2: "9", y1: "12", y2: "12" }]],
  "chevron-down": [["path", { d: "m6 9 6 6 6-6" }]],
  "moon": [["path", { d: "M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z" }]],
});
// The Tools tab's icons (Lucide 1.47.0, ISC; the rest of its icons are in tools.js).
Object.assign(ICONS, {
  "book-open": [["path", { d: "M12 7v14" }], ["path", { d: "M3 18a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h5a4 4 0 0 1 4 4 4 4 0 0 1 4-4h5a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1h-6a3 3 0 0 0-3 3 3 3 0 0 0-3-3z" }]],
  "wrench": [["path", { d: "M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.106-3.105c.32-.322.863-.22.983.218a6 6 0 0 1-8.259 7.057l-7.91 7.91a1 1 0 0 1-2.999-3l7.91-7.91a6 6 0 0 1 7.057-8.259c.438.12.54.662.219.984z" }]],
  "triangle-alert": [["path", { d: "m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3" }], ["path", { d: "M12 9v4" }], ["path", { d: "M12 17h.01" }]],
});
const VIEW_ICONS = { sessions: "terminal", fleet: "users", foryou: "inbox", profiles: "settings-2", tools: "wrench", skills: "book-open" };

// A list's empty state: an icon and one line.
const empty = (ic, text) => el("div", { class: "empty-box" }, sicon(ic, "empty-ic"), el("p", {}, text));
const pill = (state, text) => el("span", { class: "pill " + state }, el("span", { class: "dot" }), text || state);
// A member may run on another machine with another home folder, so its own home is collapsed, whatever it is.
const homeless = (p) => (p || "").replace(/^\/(?:Users|home)\/[^/]+(?=\/|$)/, "~");
const machineTag = (m) => (m ? machineMark(m) : null);
function headCount(id, n, extra) {
  const c = document.getElementById(id);
  if (c) c.replaceChildren(...(n ? [el("span", { class: "n" }, String(n))] : []), ...(extra || []));
}

const SELF = { machine: "" };
const target = (m) => (!m.machine || m.machine === SELF.machine ? m.name : m.name + "@" + m.machine);
const M = { open: null, showLeft: false };  // { key, kind } of the compose row that is open; the left members shown

// A notice above a view. A success fades after 6 s; an error stays until the next notice or a successful reload.
const FLASH = {};
function flash(id, text, bad) {
  const m = document.getElementById(id);
  clearTimeout(FLASH[id]);
  m.className = "h-msg toast" + (bad ? " bad" : "") + (text ? " on" : "");
  m.textContent = text || "";
  if (text && !bad) FLASH[id] = setTimeout(() => { if (m.textContent === text) flash(id, ""); }, 6000);
}
const mmsg = (text, bad) => flash("m-msg", text, bad);

async function control(path, m, okText) {
  try {
    const d = await post(path, { target: target(m) });
    mmsg(okText ? okText(d) : d.output || "Done.");
    refresh(true);
    return d;
  } catch (e) { mmsg(e.message, true); }
}

function sure(btn, label, fn) {  // the first press asks for confirmation (icon + "Confirm" in red), the second acts
  btn.addEventListener("click", () => {
    if (btn.dataset.sure) return fn();
    btn.dataset.sure = "1"; btn.classList.add("confirming"); btn.replaceChildren(icon(btn.dataset.icon), el("span", {}, "Confirm"));
    btn.setAttribute("aria-label", "Confirm " + label.toLowerCase()); btn.title = "Press again to " + label.toLowerCase();
    setTimeout(() => { if (btn.isConnected) { delete btn.dataset.sure; btn.classList.remove("confirming"); btn.replaceChildren(icon(btn.dataset.icon)); btn.setAttribute("aria-label", label); btn.title = label; } }, 4000);
  });
}

function memberActions(m) {
  const box = el("div", { class: "actions m-actions" });
  const mk = ibtn;
  const act = (name, label, fn, cls) => { const b = mk(name, label, fn && (() => fn(b)), cls); box.append(b); return b; };
  const key = m.machine + "/" + m.session_id;
  const open = (kind) => { M.open = M.open && M.open.key === key && M.open.kind === kind ? null : { key, kind, draft: "" }; renderMembersNow(); const t = document.querySelector("#members .compose textarea"); if (t) t.focus(); };
  if (m.status === "alive") {
    act("message-square", "Tell", () => open("tell"));
    act("message-circle-question", "Ask", () => open("ask"));
    sure(act("circle-stop", "Stop", null, "danger-hover"), "Stop", () => control("/api/members/stop", m, (d) => d.action === "stopped" ? "Stopped " + m.name + ". Its conversation is kept." : m.name + " is an interactive session, so it was asked to wrap up and leave."));
  } else {
    sure(act("rotate-ccw", "Respawn"), "Respawn", () => control("/api/members/respawn", m, (d) => "Started " + m.name + " again in the background."));
  }
  act("terminal", "Copy attach", async (b) => {
    try { const d = await post("/api/members/attach", { target: target(m) }); copy(d.command, b); mmsg(d.note || ""); }
    catch (e) { mmsg(e.message, true); }
  });
  return box;
}

function composeBox(m) {
  const ask = M.open.kind === "ask";
  const t = el("textarea", { rows: "3", class: "h-input", "aria-label": (ask ? "Question for " : "Instruction for ") + m.name, placeholder: ask ? "Ask " + m.name + " a question" : "Tell " + m.name + " what to do" });
  t.value = M.open.draft || "";
  t.addEventListener("input", () => { M.open.draft = t.value; });
  const send = el("button", { type: "button", class: "act primary ic-btn" }, sicon("send"), ask ? "Send question" : "Send instruction");
  const cancel = el("button", { type: "button", class: "act" }, "Cancel");
  const go = async () => {
    if (!t.value.trim() || send.disabled) return;
    send.disabled = true;
    try {
      const d = await post("/api/tell", { target: target(m), text: t.value, kind: M.open.kind });
      const last = (d.output || "").split("\n").pop();
      // the CLI ends with the delivery state; a failed post is not a success, whatever the request answered
      if (/: failed\b/.test(last)) mmsg("Not delivered to " + m.name + " (" + last + "). The message is kept and sent again if " + m.name + " rejoins within a day.", true);
      else mmsg("Sent to " + m.name + " as you. " + last);
      M.open = null; renderMembersNow(); refresh(true);
    } catch (e) { mmsg(e.message, true); send.disabled = false; }
  };
  send.addEventListener("click", go);
  cancel.addEventListener("click", () => { M.open = null; renderMembersNow(); });
  t.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) go(); });
  return el("div", { class: "compose" }, el("div", { class: "compose-head" }, sicon(ask ? "message-circle-question" : "message-square"), ask ? "Ask " + m.name : "Tell " + m.name, el("span", { class: "dim" }, "as you, ⌘ Enter sends")),
    t, el("div", { class: "row-actions" }, send, cancel));
}

let lastMembers = null;
// What a member is doing now, worked out by the server when it read the page's data (never stored): the raw status
// Claude Code gives it, what it holds and what it owes, and "free" only when all of that is known and empty.
const ACTIVITY = { busy: ["ok", "Working on a turn"], idle: ["dimc", "Between turns"], waiting: ["warn", "A prompt is open: it waits for an answer or a permission"], unknown: ["bad", "Claude Code did not say; treat it as busy"] };
function nowLine(m, now) {
  const kids = [];
  if (m.status === "alive") {
    const a = m.activity || "unknown";
    const [cls, what] = ACTIVITY[a] || ["dimc", "Status reported by Claude Code"];
    const read = m.as_of ? "Read at " + new Date(m.as_of * 1000).toLocaleTimeString() + (m.machine ? " on " + m.machine : "") : "";
    kids.push(el("span", { class: "pill " + cls, title: what + (read ? ". " + read : "") }, el("span", { class: "dot" }), a));
    if (m.free) kids.push(el("span", { class: "tag free" }, "free"));
  }
  for (const t of m.held || []) kids.push(el("span", { class: "tag", title: t.title }, "holds #" + t.id + " " + t.title));
  for (const u of m.unanswered || []) kids.push(el("span", { class: "tag ghost", title: when(u.created_at) }, u.kind + " " + u.id + " from " + u.sender + " unanswered, " + ago(u.created_at, now)));
  return kids.length ? el("div", { class: "ml-now" }, kids) : null;
}

function renderMembersNow() { if (lastMembers) renderMembers(lastMembers.data, lastMembers.now, true); }

function renderMembers(data, now, force) {
  if (data.machine) SELF.machine = data.machine;
  if (data.home && !H.home) H.home = data.home;
  lastMembers = { data, now };
  if (S.data && !document.getElementById("view-sessions").hidden && !S.renaming && !document.querySelector(".s-menu, .s-btn[data-sure]")) renderSessions();  // held and asks come from the members
  if (!force && (document.querySelector("#members .compose textarea") || document.querySelector("#members button[data-sure]"))) return;  // never wipe what is being typed or a pending confirmation
  const order = { alive: 0, dead: 1, left: 2 };
  const rows = data.members.slice().sort((a, b) => order[a.status] - order[b.status] || (b.joined_at || 0) - (a.joined_at || 0));
  const here = rows.filter((m) => m.status !== "left"), left = rows.filter((m) => m.status === "left");
  const alive = here.filter((m) => m.status === "alive").length;
  const read = rows.find((m) => m.as_of && (!m.machine || m.machine === SELF.machine));
  headCount("n-members", here.length, rows.length ? [el("span", { class: "dim" }, alive + " alive"),
    read ? el("span", { class: "dim" }, "· state read " + new Date(read.as_of * 1000).toLocaleTimeString()) : null].filter(Boolean) : []);
  const box = document.getElementById("members");
  if (!rows.length) return box.replaceChildren(empty("users", "No sessions have joined this fleet yet. Run /fleet join in a session."));
  const row = (m) => {
    const li = el("li", { class: "row ml-row " + m.status },
      el("span", { class: "ml-status" }, pill(m.status)),
      el("span", { class: "ml-name" }, el("strong", {}, m.name), el("code", { class: "dim" }, m.session_id.slice(0, 8))),
      el("span", { class: "ml-machine" }, machineTag(m.machine)),
      el("code", { class: "ml-folder", title: m.cwd }, !m.machine || m.machine === SELF.machine ? tilde(m.cwd || "") : homeless(m.cwd)),
      el("span", { class: "ml-when dim", title: when(m.joined_at) }, ago(m.joined_at, now)),
      memberActions(m), nowLine(m, now));
    if (M.open && M.open.key === m.machine + "/" + m.session_id) li.append(composeBox(m));
    return li;
  };
  const parts = [here.length ? el("ul", { class: "list ml" }, here.map(row))
    : empty("users", "No session is in the fleet right now. Run /fleet join in a session.")];
  if (left.length) {
    // Sessions that ended or ran /fleet leave: closed by default, opened only for a respawn. Kept open across polls.
    const label = el("summary", { class: "dim" });
    const d = el("details", { class: "ml-left" }, label, el("ul", { class: "list ml" }, left.map(row)));
    const say = () => { label.textContent = (d.open ? "Hide " : "Show ") + left.length + " left"; };
    d.open = M.showLeft; say();
    d.addEventListener("toggle", () => { M.showLeft = d.open; say(); });
    parts.push(d);
  }
  box.replaceChildren(...parts);
}

function renderTodos(data) {
  const rows = data.todos;
  const live = rows.filter((t) => t.state !== "done").length;
  headCount("n-todos", live, rows.length > live ? [el("span", { class: "dim" }, (rows.length - live) + " done")] : []);
  const box = document.getElementById("todos");
  if (!rows.length) return box.replaceChildren(empty("list-todo", "The backlog is empty."));
  const item = (t) => el("li", { class: "row td-row " + t.state },
    el("span", { class: "td-id dim" }, "#" + t.id),
    el("span", { class: "td-main" }, el("span", { class: "td-title" }, t.title),
      t.notes ? el("details", { class: "td-notes" }, el("summary", { class: "dim" }, "Notes"), el("div", { class: "dim" }, t.notes)) : null),
    el("span", { class: "td-holder" }, t.claimed_by ? el("span", { class: "tag" }, t.claimed_by) : t.reserved_for ? el("span", { class: "tag ghost" }, "for " + t.reserved_for) : null,
      t.owner && t.owner !== t.claimed_by ? el("span", { class: "tag" + (t.owner_gone ? " gone" : ""), title: t.owner_gone ? "No live member has this name" : "Meant for this member" }, "for " + t.owner + (t.owner_gone ? " (gone)" : "")) : null,
      t.state !== "done" && (t.waits_on || []).length ? el("span", { class: "tag ghost" }, "waits on " + t.waits_on.map((i) => "#" + i).join(", "))
        : t.state === "open" && (t.after || []).length ? el("span", { class: "tag free" }, "ready") : null),
    !t.ref ? el("span", {}) : /^https?:\/\//.test(t.ref) ? el("a", { class: "td-ref mono", href: t.ref, target: "_blank", rel: "noopener noreferrer", title: t.ref }, t.ref)
      : el("code", { class: "td-ref dim", title: t.ref }, t.ref),
    el("span", { class: "td-machine" }, machineTag(t.machine)));
  const group = (state, label) => {
    const g = rows.filter((t) => t.state === state);
    return g.length ? el("div", { class: "group" }, el("div", { class: "group-head" }, pill(state, label), el("span", { class: "dim" }, String(g.length))), el("ul", { class: "list" }, g.map(item))) : null;
  };
  const done = rows.filter((t) => t.state === "done");
  box.replaceChildren(...[group("open", "Open"), group("claimed", "Claimed"),
    done.length ? el("details", { class: "group" }, el("summary", {}, pill("done", "Done"), el("span", { class: "dim" }, String(done.length))), el("ul", { class: "list" }, done.map(item))) : null].filter(Boolean));
}

function initTodoForm() {
  document.getElementById("todo-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = (id) => document.getElementById(id);
    try {
      const d = await post("/api/todos/add", { title: f("todo-title").value, ref: f("todo-ref").value, notes: f("todo-notes").value });
      flash("todo-msg", "Added to-do " + d.id + ".");
      for (const id of ["todo-title", "todo-ref", "todo-notes"]) f(id).value = "";
      refresh(true);
    } catch (err) { flash("todo-msg", err.message, true); }
  });
}

// ---------------------------------------------------------------- For you

const Y = { items: [], drafts: new Map(), answering: null };
const fymsg = (text, bad) => flash("fy-msg", text, bad);

function setBadge(n) {
  const b = document.querySelector('#tabs button[data-view="foryou"]');
  if (!b) return;
  b.replaceChildren(sicon(VIEW_ICONS.foryou), el("span", { class: "w" }, "For you"), n ? el("span", { class: "badge", "aria-label": n + " waiting for you" }, String(n)) : "");
  document.title = n ? "(" + n + ") Fleet" : "Fleet";
}

function lungoItem(i, now) {  // read from Lungo when the page loaded; acted on in Lungo, never here
  return el("li", { class: "fy-item k-lungo" },
    el("div", { class: "fy-head" }, el("span", { class: "kind k-lungo" }, i.lungo_kind || i.attention),
      el("strong", {}, i.title), machineTag(i.machine),
      i.created_at ? el("span", { class: "dim", title: when(i.created_at) }, ago(i.created_at, now)) : null),
    el("div", { class: "msg-body" }, linkify(i.body)),
    el("div", { class: "fy-reply" }, "From Lungo (job " + i.job + "). Act on it in Lungo."));
}

function fyItem(i, now) {
  if (i.kind === "lungo") return lungoItem(i, now);
  const done = i.answered_at !== null;
  const kind = i.kind === "notify" ? "notice" : i.kind;
  const kids = [el("div", { class: "fy-head" }, el("span", { class: "kind k-" + i.kind }, kind),
    el("strong", {}, i.sender), SELF.machine && i.machine !== SELF.machine ? machineTag(i.machine) : null,
    el("span", { class: "dim", title: when(i.created_at) }, ago(i.created_at, now))),
    el("div", { class: "msg-body" }, linkify(i.body))];
  if (done) { kids.push(el("div", { class: "fy-reply" }, i.reply ? "You answered: " + i.reply : "Dismissed")); return el("li", { class: "fy-item done" }, kids); }
  const input = el("textarea", { rows: "2", class: "h-input", "aria-label": "Your answer to " + i.sender, placeholder: i.kind === "ask" ? "Your answer" : "Reply to " + i.sender + " (optional)" });
  input.value = Y.drafts.get(i.ref) || "";
  input.addEventListener("input", () => Y.drafts.set(i.ref, input.value));
  const send = ibtn("reply", i.kind === "ask" ? "Answer" : "Reply", null, "primary");
  const dismiss = ibtn("x", "Dismiss");
  const run = async (path, body, ok) => {
    send.disabled = dismiss.disabled = true;
    try { await post(path, body); Y.drafts.delete(i.ref); fymsg(ok); await loadInbox(); refresh(true); }
    catch (e) { fymsg(e.message, true); send.disabled = dismiss.disabled = false; }
  };
  send.addEventListener("click", () => { if (input.value.trim()) run("/api/inbox/answer", { ref: i.ref, text: input.value }, "Answered. " + i.sender + " has it."); });
  dismiss.addEventListener("click", () => run("/api/inbox/dismiss", { ref: i.ref }, i.kind === "ask" ? "Dismissed. " + i.sender + " was told you did not answer." : "Dismissed."));
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) send.click(); });
  kids.push(el("div", { class: "fy-answer" }, input, el("div", { class: "row-actions" }, send, dismiss)));
  return el("li", { class: "fy-item k-" + i.kind }, kids);
}

function renderInbox(data) {
  if (data.machine) SELF.machine = data.machine;
  Y.items = data.items; Y.open = data.open;
  setBadge(data.open);
  headCount("n-foryou", data.open);
  const box = document.getElementById("foryou");
  if (box.querySelector("textarea:focus")) return;  // never wipe what is being typed
  const now = Date.now();
  const open = data.items.filter((i) => i.answered_at === null), done = data.items.filter((i) => i.answered_at !== null);
  const kids = [];
  if (data.lungo) kids.push(el("p", { class: "fy-source " + (data.lungo.ok ? "dim" : "bad") }, data.lungo.line));
  kids.push(open.length ? el("ul", { class: "list fy" }, open.map((i) => fyItem(i, now)))
    : empty("inbox", data.lungo && !data.lungo.ok ? "Nothing from the fleet. Lungo could not be read." : "Nothing is waiting for you."));
  if (done.length) kids.push(el("details", { class: "group" }, el("summary", {}, "Answered or dismissed", el("span", { class: "dim" }, String(done.length))), el("ul", { class: "list fy" }, done.map((i) => fyItem(i, now)))));
  box.replaceChildren(...kids);
}

async function loadInbox() {
  try { renderInbox(await getJSON("/api/inbox")); }
  catch (e) { fymsg("Cannot load your inbox: " + e.message, true); }
}

// ---------------------------------------------------------------- requests and folders

const H = { home: "" };  // the serving machine's home folder, shown as ~

async function post(path, body) {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  let data = {};
  try { data = await r.json(); } catch (e) {}
  if (!r.ok) throw new Error(data.error || path + " " + r.status);
  return data;
}

const tilde = (p) => (H.home && (p === H.home || p.startsWith(H.home.replace(/\/+$/, "") + "/")) ? "~" + p.slice(H.home.replace(/\/+$/, "").length) : p);

// A tree of folders: one node per path segment, a chain of single-child folders with no sessions of its own is
// shown as one node ("work/shop/api"), and a count is every session at or below the node.
const folderParts = (r) => (r.folder ? tilde(r.folder) : "(no folder)").split("/").filter(Boolean);
const folderKey = (r) => "/" + folderParts(r).join("/");

function folderTree(rows) {
  const root = { seg: "", path: "", kids: new Map(), own: 0, count: 0 };
  for (const r of rows) {
    let n = root;
    n.count++;
    let path = "";
    for (const seg of folderParts(r)) {
      path += "/" + seg;
      if (!n.kids.has(seg)) n.kids.set(seg, { seg, path, kids: new Map(), own: 0, count: 0 });
      n = n.kids.get(seg); n.count++;
    }
    n.own++;
  }
  const merge = (n) => {
    n.kids = new Map([...n.kids.values()].map((k) => { const m = merge(k); return [m.seg, m]; }));
    while (n.kids.size === 1 && n.own === 0 && n.seg) {
      const [k] = n.kids.values();
      n = { seg: n.seg + "/" + k.seg, path: k.path, kids: k.kids, own: k.own, count: k.count };
    }
    return n;
  };
  const top = merge(root);
  // the shared leading folders (the home folder, say) are not worth a node of their own
  let n = top;
  while (n.kids.size === 1 && n.own === 0) { const [k] = n.kids.values(); n = { seg: (n.seg ? n.seg + "/" : "") + k.seg, path: k.path, kids: k.kids, own: k.own, count: k.count }; }
  return { top, base: n };
}

// Text with a break opportunity after each slash, so a path wraps between segments and never inside one.
function slashBreaks(text) {
  const out = [];
  text.split("/").forEach((part, i, all) => { out.push(part + (i < all.length - 1 ? "/" : "")); if (i < all.length - 1) out.push(document.createElement("wbr")); });
  return out;
}

// ---------------------------------------------------------------- Profiles

// P.folder: a listed folder's absolute path, or null for every folder. P.editing: the profile whose switches show.
// P.draft: the switches as edited and not yet saved, or null. P.closed: tree nodes folded by hand (or by default).
const P = { data: null, folder: null, editing: null, draft: null, busy: false, closed: null };
const GROUPS = [
  { kind: "pluginDir", title: "Plugin folders", icon: "folder", note: "Loaded with --plugin-dir: skills, commands and hooks from a local checkout." },
  { kind: "mcp", title: "MCP servers", icon: "server", note: "Off means denied in the profile's settings." },
  { kind: "plugin", title: "Marketplace plugins", icon: "package", note: "Installed plugins; off means disabled for this profile." },
];
// Lucide 0.460.0 (ISC) path data, as the icons above.
Object.assign(ICONS, {
  "folder": [["path", { d: "M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z" }]],
  "chevron-down": [["path", { d: "m6 9 6 6 6-6" }]],
  "chevron-right": [["path", { d: "m9 18 6-6-6-6" }]],
  "lock": [["rect", { width: "18", height: "11", x: "3", y: "11", rx: "2", ry: "2" }], ["path", { d: "M7 11V7a5 5 0 0 1 10 0v4" }]],
  "server": [["rect", { width: "20", height: "8", x: "2", y: "2", rx: "2", ry: "2" }], ["rect", { width: "20", height: "8", x: "2", y: "14", rx: "2", ry: "2" }], ["line", { x1: "6", x2: "6.01", y1: "6", y2: "6" }], ["line", { x1: "6", x2: "6.01", y1: "18", y2: "18" }]],
  "package": [["path", { d: "M11 21.73a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73z" }], ["path", { d: "M12 22V12" }], ["path", { d: "m3.3 7 7.703 4.734a2 2 0 0 0 1.994 0L20.7 7" }], ["path", { d: "m7.5 4.27 9 5.15" }]],
  "layers": [["path", { d: "m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z" }], ["path", { d: "m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65" }], ["path", { d: "m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65" }]],
  "refresh-cw": [["path", { d: "M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8" }], ["path", { d: "M21 3v5h-5" }], ["path", { d: "M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16" }], ["path", { d: "M8 16H3v5" }]],
});
const sicon = (name, cls) => { const s = icon(name); s.setAttribute("class", "ic" + (cls ? " " + cls : "")); return s; };

const pmsg = (text, bad) => flash("p-msg", text, bad);

const isOn = (d, t) => (t.kind === "pluginDir" ? d.pluginDirs.includes(t.id) : t.kind === "mcp" ? !d.denied.includes(t.id) : !d.disabledPlugins.includes(t.id));
const flip = (list, id) => (list.includes(id) ? list.filter((x) => x !== id) : list.concat([id]));
const draftOf = (p) => ({ pluginDirs: p.pluginDirs.slice(), denied: p.denied.slice(), disabledPlugins: p.disabledPlugins.slice() });
const profileNamed = (name) => (P.data ? P.data.profiles.find((p) => p.name === name) || null : null);
const usersOf = (name) => P.data.folders.filter((f) => f.source.profile === name);

// The tools whose switch differs between the saved profile and the draft.
function changed() {
  const p = profileNamed(P.editing);
  if (!p || !P.draft) return [];
  return P.data.tools.filter((t) => isOn(p, t) !== isOn(P.draft, t));
}
const isDirty = () => changed().length > 0;

function leaveDraft() {
  if (!isDirty()) return true;
  if (!confirm("Discard unsaved changes to " + P.editing + "?")) return false;
  P.draft = null;
  return true;
}

// A profile's colour: a hue from its name, so "work" is the same colour everywhere and forever.
function hue(name) { let h = 0; for (let i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) >>> 0; return (h % 24) * 15; }
const chip = (name, cls) => el("span", { class: "chip" + (cls ? " " + cls : ""), style: "--h:" + hue(name) }, name);
// A machine as its picture and name: ui/machine-<name>.webp when that file exists, else its coloured chip.
// A name whose picture failed to load is remembered, so later renders go straight to the chip.
const NO_PICTURE = new Set();
function machineMark(m) {
  if (!m || !/^[a-z0-9-]+$/.test(m) || NO_PICTURE.has(m)) return chip(m);
  const img = el("img", { src: "/machine-" + m + ".webp", width: "28", height: "28", alt: "" });
  const mark = el("span", { class: "mach" }, img, el("span", { class: "w" }, m));
  img.addEventListener("error", () => { NO_PICTURE.add(m); mark.replaceWith(chip(m)); });
  return mark;
}

// A select that is not the browser's: a button showing the choice, and a list that opens under it.
// options: [{ value, title, sub, chip, n }]; n is a count shown at the option's right. `lead` is a picture or icon
// at the start of the button. Arrow keys move, Enter or Space picks, Escape closes. The list is fixed to the window,
// under the button or above it when there is no room, and scrolls when long. `more`: { cls, tip, changed, stop } adds
// classes, a tooltip for the button, the staged mark, and keeps clicks and keys from reaching a row that holds it.
function dropdown(label, value, options, onPick, disabled, lead, more) {
  more = more || {};
  const box = el("div", { class: "dd" + (more.cls ? " " + more.cls : "") + (more.changed ? " changed" : "") });
  if (more.stop) for (const t of ["click", "keydown", "dblclick"]) box.addEventListener(t, (e) => e.stopPropagation());
  const cur = options.find((o) => o.value === value) || options[0];
  const face = (o) => [o.chip ? chip(o.chip) : el("span", { class: "dd-title" }, o.title), o.sub ? el("span", { class: "dd-sub" }, o.sub) : null];
  const btn = el("button", { type: "button", class: "dd-btn", "aria-haspopup": "listbox", "aria-expanded": "false", "aria-label": label + ": " + cur.title, title: more.tip || label, disabled }, lead || null, ...face(cur), sicon("chevron-down", "dd-chev"));
  const menu = el("ul", { class: "dd-menu", role: "listbox", "aria-label": label, hidden: true });
  const items = options.map((o) => {
    const li = el("li", { role: "option", tabindex: "-1", "aria-selected": o.value === value ? "true" : "false", "aria-disabled": o.disabled ? "true" : null, title: o.tip || null,
      class: (o.value === value ? "sel" : "") + (o.disabled ? " off" : "") },
      el("span", { class: "dd-check" }, o.value === value ? sicon("check") : null), el("span", { class: "dd-col" }, ...face(o)),
      o.n !== undefined ? el("span", { class: "fx-n dd-n" }, String(o.n)) : null);
    li.addEventListener("click", () => { if (o.disabled) return; close(); if (o.value !== value) onPick(o.value); });
    menu.append(li);
    return li;
  });
  const outside = (e) => { if (!box.contains(e.target)) close(); };
  const scrolled = (e) => {  // the list follows its button while the page moves under it, and goes when the button leaves the window
    if (menu.contains(e.target)) return;
    const r = btn.getBoundingClientRect();
    if (r.bottom < 0 || r.top > innerHeight) close(); else place();
  };
  function place() {
    const r = btn.getBoundingClientRect(), gap = 4, edge = 8;
    menu.style.maxHeight = ""; menu.style.minWidth = r.width + "px";
    const need = menu.offsetHeight, below = innerHeight - r.bottom - edge - gap, above = r.top - edge - gap;
    const down = need <= below || below >= above, room = Math.max(96, down ? below : above);
    menu.style.maxHeight = room + "px";
    const h = Math.min(need, room);
    menu.style.top = Math.max(edge, down ? r.bottom + gap : r.top - gap - h) + "px";
    menu.style.left = Math.max(edge, Math.min(r.left, innerWidth - menu.offsetWidth - edge)) + "px";
  }
  function open() {
    menu.hidden = false; btn.setAttribute("aria-expanded", "true"); box.classList.add("open");
    place();
    (items.find((li) => li.classList.contains("sel")) || items[0]).focus({ preventScroll: true });
    (items.find((li) => li.classList.contains("sel")) || items[0]).scrollIntoView({ block: "nearest" });
    document.addEventListener("mousedown", outside);
    document.addEventListener("scroll", scrolled, true);
    addEventListener("resize", close);
  }
  function close(focus) {
    menu.hidden = true; btn.setAttribute("aria-expanded", "false"); box.classList.remove("open");
    document.removeEventListener("mousedown", outside);
    document.removeEventListener("scroll", scrolled, true);
    removeEventListener("resize", close);
    if (focus) btn.focus();
  }
  btn.addEventListener("click", () => (menu.hidden ? open() : close()));
  btn.addEventListener("keydown", (e) => { if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); open(); } });
  menu.addEventListener("keydown", (e) => {
    const i = items.indexOf(document.activeElement);
    if (e.key === "ArrowDown") { e.preventDefault(); items[Math.min(items.length - 1, i + 1)].focus(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); items[Math.max(0, i - 1)].focus(); }
    else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); if (i >= 0) items[i].click(); }
    else if (e.key === "Escape") { e.preventDefault(); close(true); }
    else if (e.key === "Tab") close();
  });
  box.append(btn, menu);
  return box;
}

// A switch for a choice of two, on or off: a pill track and a round knob. A real control (role="switch", aria-checked): a click, Space or
// Enter flips it, a locked one shows its state and cannot move. `more`: { cls, tip, changed, stop }.
function toggleSwitch(label, on, onChange, disabled, more) {
  more = more || {};
  const btn = el("button", { type: "button", class: "tgl" + (more.cls ? " " + more.cls : "") + (more.changed ? " changed" : ""), role: "switch", "aria-checked": String(!!on),
    "aria-label": label, title: more.tip || label, disabled: !!disabled }, el("span", { class: "tgl-track" }, el("span", { class: "tgl-knob" })));
  btn.addEventListener("click", (e) => {
    if (more.stop) e.stopPropagation();
    if (btn.disabled) return;
    const home = btn.closest("#sk-tree, #sk-pane, #sk-card"), had = document.activeElement === btn;
    onChange(btn.getAttribute("aria-checked") !== "true");
    if (had && !btn.isConnected && home) {  // the list was drawn again: keep the keyboard on the same switch
      const again = [...home.querySelectorAll(".tgl")].find((x) => x.getAttribute("aria-label") === label);
      if (again) again.focus({ preventScroll: true });
    }
  });
  if (more.stop) for (const t of ["keydown", "dblclick"]) btn.addEventListener(t, (e) => e.stopPropagation());
  return btn;
}

function sourceLine(s) {
  if (s.kind === "here") return [el("span", {}, "New sessions here run"), chip(s.profile), el("span", { class: "dim" }, "set in this folder")];
  if (s.kind === "inherited" && s.profile) return [el("span", {}, "New sessions here run"), chip(s.profile), el("span", { class: "dim" }, "inherited from "), el("code", {}, s.from)];
  if (s.kind === "inherited") return [el("span", {}, "A hand-written file in "), el("code", {}, s.from), el("span", {}, " decides.")];
  if (s.kind === "custom") return [el("span", {}, "A hand-written .claude-launch in this folder decides its tools.")];
  return [el("span", {}, "No profile applies here, so new sessions get the launcher's defaults.")];
}

// ---- the folder tree: connector lines, a folder icon per row, the profile as a coloured chip

function renderProfilesTree() {
  const box = document.getElementById("p-tree");
  const folders = P.data.folders;
  const byKey = new Map(folders.map((f) => [folderKey({ folder: f.path }), f]));
  const { top, base } = folderTree(folders.map((f) => ({ folder: f.path })));
  const used = (n) => folders.reduce((sum, x) => { const k = folderKey({ folder: x.path }); return sum + (k === n.path || k.startsWith(n.path + "/") ? x.sessions : 0); }, 0);
  const byUse = (list) => list.map((n) => [used(n), n]).sort((a, b) => b[0] - a[0] || a[1].seg.localeCompare(b[1].seg)).map((x) => x[1]);
  if (!P.closed) {  // a folder with many subfolders (a pile of scratch runs) starts folded
    P.closed = new Set();
    const walk = (n) => { if (n.kids.size > 8) P.closed.add(n.path); n.kids.forEach(walk); };
    walk(base);
  }
  const selKey = P.folder ? folderKey({ folder: P.folder }) : null;
  const pick = (f) => { if (!f || !leaveDraft()) return; P.folder = f.path; P.editing = f.source.profile; P.draft = null; renderProfiles(); };
  const item = (n) => {
    const f = byKey.get(n.path);
    const kids = byUse([...n.kids.values()]);
    const closed = P.closed.has(n.path) && !(selKey && selKey.startsWith(n.path + "/"));
    const onPath = selKey && (selKey === n.path || selKey.startsWith(n.path + "/"));
    const tog = kids.length ? el("button", { type: "button", class: "t-tog", "aria-label": (closed ? "Open " : "Fold ") + n.seg, "aria-expanded": closed ? "false" : "true" }, sicon(closed ? "chevron-right" : "chevron-down"))
      : el("span", { class: "t-tog t-none" });
    if (kids.length) tog.addEventListener("click", () => { P.closed.has(n.path) ? P.closed.delete(n.path) : P.closed.add(n.path); renderProfilesTree(); });
    const s = f ? f.source : null;
    const right = s && s.profile ? chip(s.profile, s.kind === "here" ? "" : "ghost") : kids.length && closed ? el("span", { class: "t-n" }, String(kids.length)) : null;
    const row = el("button", { type: "button", class: "t-row" + (f && P.folder === f.path ? " sel" : "") + (f ? "" : " pass"), disabled: !f, title: f ? f.display + (s.kind === "inherited" && s.profile ? ", inherits " + s.profile : "") : null, "aria-current": f && P.folder === f.path ? "true" : null },
      sicon("folder", "t-ic"), el("span", { class: "t-name" }, ...slashBreaks(n.seg)), right);
    row.addEventListener("click", () => pick(f));
    return el("li", { class: onPath ? "on-path" : "" }, el("div", { class: "t-line" }, tog, row), kids.length && !closed ? el("ul", {}, kids.map(item)) : null);
  };
  const all = el("button", { type: "button", class: "t-row t-all" + (P.folder === null ? " sel" : ""), "aria-current": P.folder === null ? "true" : null },
    sicon("layers", "t-ic"), el("span", { class: "t-name" }, "All folders"), el("span", { class: "t-n" }, P.data.profiles.length + " profiles"));
  all.addEventListener("click", () => { if (!leaveDraft()) return; P.folder = null; P.editing = null; P.draft = null; renderProfiles(); });
  const rootLabel = base.seg && base !== top ? el("div", { class: "t-root mono", title: base.seg }, base.seg.replace(/^\/?/, "")) : null;
  box.replaceChildren(all, ...(rootLabel ? [rootLabel] : []), el("ul", { class: "t-tree" }, byUse([...base.kids.values()]).map(item)));
}

// ---- writes

async function setFolderProfile(name) {
  if (P.busy) return;
  P.busy = true; pmsg("");
  try {
    const d = await post("/api/profiles/folder", { folder: P.folder, profile: name });
    const f = P.data.folders.find((x) => x.path === P.folder);
    pmsg((f ? f.display : P.folder) + (name ? " now uses " + name + "." : " now inherits."));
    P.editing = d.source.profile; P.draft = null;
  } catch (e) { pmsg(e.message, true); }
  P.busy = false;  // before the reload, which draws the select: drawn while busy, it would stay disabled
  await loadProfiles();
}

async function saveProfile(btn) {
  if (P.busy || !P.draft) return;
  const p = profileNamed(P.editing);
  P.busy = true; btn.disabled = true; btn.textContent = "Saving"; pmsg("");
  try {
    const tools = P.data.tools;
    const r = await post("/api/profiles/save", { name: p.name, denied: P.draft.denied, disabledPlugins: P.draft.disabledPlugins,
      pluginDirs: tools.filter((t) => t.kind === "pluginDir" && isOn(P.draft, t)).map((t) => t.id).concat(P.draft.pluginDirs.filter((d) => !tools.some((t) => t.id === d))) });
    if (!r.committed) pmsg("No change to save.");
    else if (r.pushed) pmsg("Saved and pushed: " + r.message);
    else if (!r.hasRemote) pmsg("Saved and committed " + r.commit + ". The repository has no remote to push to.");
    else pmsg("Committed " + r.commit + ", but the push failed: " + r.pushError, true);
    P.draft = null;
    P.busy = false;
    await loadProfiles();
  } catch (e) { pmsg(e.message, true); btn.disabled = false; btn.textContent = "Save and push"; } finally { P.busy = false; }
}

// ---- the right-hand side

const profileOptions = () => P.data.profiles.map((p) => {
  const n = usersOf(p.name).length;
  return { value: p.name, title: p.name, chip: p.name, sub: p.repo + " · " + (n ? n + (n === 1 ? " folder" : " folders") : "no folder") };
});

function scopeCard() {
  const d = P.data;
  const f = P.folder ? d.folders.find((x) => x.path === P.folder) : null;
  if (!f) {
    const rows = d.profiles.map((p) => {
      const users = usersOf(p.name);
      const li = el("li", { class: "pl-row" + (P.editing === p.name ? " sel" : "") },
        el("button", { type: "button", class: "pl-pick", "aria-pressed": P.editing === p.name ? "true" : "false" },
          chip(p.name), el("code", { class: "pl-repo" }, p.repo),
          el("span", { class: "pl-n" }, users.length ? users.length + (users.length === 1 ? " folder" : " folders") : "unused")),
        users.length ? el("div", { class: "pl-users" }, users.map((u) => el("span", { class: "tag mono" }, u.display))) : null);
      li.querySelector("button").addEventListener("click", () => { if (!leaveDraft()) return; P.editing = p.name; P.draft = null; renderProfiles(); });
      return li;
    });
    return el("section", { class: "card" }, el("div", { class: "card-head" }, el("h3", {}, "Every profile"), el("span", { class: "dim" }, "Pick one to see and change its switches.")),
      el("ul", { class: "pl" }, rows));
  }
  const s = f.source;
  const crumbs = f.display.split("/").filter(Boolean);
  const head = el("div", { class: "card-head" }, el("h3", { class: "crumb mono" }, crumbs.map((c, i) => el("span", { class: i === crumbs.length - 1 ? "last" : "" }, (i ? "/" : "") + c))),
    el("span", { class: "dim" }, f.sessions ? f.sessions + (f.sessions === 1 ? " session" : " sessions") : "no session yet"));
  const body = el("div", { class: "src" }, el("div", { class: "src-line" }, sourceLine(s)));
  if (s.kind !== "custom") {
    const opts = [{ value: "", title: "inherit", sub: "use the profile of the nearest folder above" }].concat(profileOptions());
    body.append(el("div", { class: "src-set" }, el("span", { class: "dim" }, "Profile for this folder"),
      dropdown("Profile for this folder", s.kind === "here" ? s.profile : "", opts, (v) => { if (leaveDraft()) setFolderProfile(v || null); }, P.busy)));
  }
  if (s.content) body.append(el("pre", { class: "mono p-pre" }, s.content));
  return el("section", { class: "card" }, head, body);
}

function editorCard(p) {
  if (!P.draft) P.draft = draftOf(p);
  const users = usersOf(p.name);
  const head = el("div", { class: "card-head" }, el("h3", {}, "Switches of"),
    dropdown("Profile to edit", p.name, profileOptions(), (v) => { if (!leaveDraft()) return; P.editing = v; P.draft = null; renderProfiles(); }),
    el("span", { class: "dim" }, "kept in ", el("code", {}, p.repo)));
  const kids = [head];
  if (users.length > 1) kids.push(el("p", { class: "shared" }, "Shared by " + users.length + " folders: a change here applies to all of them."));
  const diff = new Set(changed().map((t) => t.id));
  for (const g of GROUPS) {
    const tools = P.data.tools.filter((t) => t.kind === g.kind);
    if (!tools.length) continue;
    const on = tools.filter((t) => isOn(P.draft, t)).length;
    const list = el("ul", { class: "tl" });
    for (const t of tools) {
      const v = isOn(P.draft, t);
      const sw = el("button", { type: "button", role: "switch", class: "sw" + (v ? " on" : ""), "aria-checked": v ? "true" : "false", "aria-label": t.label, disabled: t.locked },
        el("span", { class: "sw-track" }, el("span", { class: "sw-knob" })), el("span", { class: "sw-text" }, v ? "On" : "Off"));
      sw.addEventListener("click", () => {
        if (t.kind === "pluginDir") P.draft.pluginDirs = flip(P.draft.pluginDirs, t.id);
        else if (t.kind === "mcp") P.draft.denied = flip(P.draft.denied, t.id);
        else P.draft.disabledPlugins = flip(P.draft.disabledPlugins, t.id);
        renderProfiles();
      });
      list.append(el("li", { class: "tl-row" + (v ? "" : " off") + (diff.has(t.id) ? " changed" : "") },
        el("span", { class: "tl-label" }, t.label),
        el("code", { class: "tl-id" }, t.id),
        t.locked ? el("span", { class: "badge-lock", title: "Always on" }, sicon("lock"), "always on") : diff.has(t.id) ? el("span", { class: "badge-chg" }, "changed") : el("span", {}),
        sw));
    }
    kids.push(el("div", { class: "tg" }, el("div", { class: "tg-head" }, sicon(g.icon, "tg-ic"), el("h4", {}, g.title), el("span", { class: "tg-n" }, on + " of " + tools.length + " on")),
      el("p", { class: "tg-note dim" }, g.note), list));
  }
  const n = diff.size;
  const revert = el("button", { type: "button", class: "act", disabled: !n }, "Revert");
  revert.addEventListener("click", () => { P.draft = null; renderProfiles(); });
  const save = el("button", { type: "button", class: "act primary", disabled: !n }, "Save and push");
  save.addEventListener("click", () => saveProfile(save));
  kids.push(el("div", { class: "savebar" + (n ? " dirty" : "") }, el("span", {}, n ? n + (n === 1 ? " unsaved change" : " unsaved changes") + " to " + p.name : "No unsaved changes"), el("span", { class: "grow" }), revert, save));
  return el("section", { class: "card editor" }, kids);
}

function renderProfiles() {
  const main = document.getElementById("p-main");
  const d = P.data;
  if (!d.configured) {
    document.getElementById("p-tree").replaceChildren();
    return main.replaceChildren(el("section", { class: "card" }, el("p", {}, "Profiles are not set up on this machine. Write profiles.json in the fleet's folder, for example:"),
      el("pre", { class: "mono p-pre" }, '{"roots": ["~/projects/my-env"], "default_dirs": [], "locked": {}, "hidden": []}'),
      el("p", { class: "dim" }, "roots are the repositories whose claude/profiles/ hold <name>.args and <name>.json.")));
  }
  document.getElementById("n-profiles").textContent = d.folders.length ? String(d.folders.length) : "";
  if (P.folder && !d.folders.some((x) => x.path === P.folder)) P.folder = null;
  if (!P.editing && !P.folder) P.editing = d.profiles.length ? d.profiles[0].name : null;
  renderProfilesTree();
  const refreshBtn = el("button", { type: "button", class: "act ic-btn" }, sicon("refresh-cw"), "Refresh tools");
  refreshBtn.addEventListener("click", async () => { refreshBtn.disabled = true; await loadProfiles(true); });
  const kids = [el("div", { class: "p-bar" },
    el("span", { class: "dim" }, "Which tools new sessions get in each folder. Running sessions keep theirs until restarted."),
    d.auditFindings ? el("span", { class: "warn-chip" }, d.auditFindings + (d.auditFindings === 1 ? " cleanup finding" : " cleanup findings") + (d.auditHint ? ": run " + d.auditHint : "")) : null,
    el("span", { class: "grow" }), refreshBtn)];
  if (d.toolsError) kids.push(el("p", { class: "h-msg bad" }, "MCP servers unavailable: " + d.toolsError));
  kids.push(scopeCard());
  const p = profileNamed(P.editing);
  if (p) kids.push(editorCard(p));
  else if (P.editing) kids.push(el("section", { class: "card" }, el("p", { class: "h-msg bad" }, "No " + P.editing + ".args was found in any root, so new sessions here fail to start until it exists.")));
  const focused = document.activeElement && document.activeElement.getAttribute("aria-label");
  main.replaceChildren(...kids);
  if (focused) { const again = [...main.querySelectorAll("[aria-label]")].find((x) => x.getAttribute("aria-label") === focused); if (again) again.focus(); }
}

async function loadProfiles(refresh) {
  const main = document.getElementById("p-main");
  if (!P.data) main.replaceChildren(el("p", { class: "dim" }, "Reading the profiles. The MCP server list can take a few seconds."));
  try {
    P.data = await getJSON("/api/profiles" + (refresh ? "?refresh=1" : ""));
    const shown = document.getElementById("p-msg");
    if (refresh && shown.classList.contains("bad")) pmsg("");  // a fresh tool list answers the old error
    if (!H.home) H.home = P.data.home;
    renderProfiles();
  } catch (e) { pmsg("Cannot load the profiles: " + e.message, true); }
}

function initProfiles() {
  addEventListener("beforeunload", (e) => { if (isDirty()) { e.preventDefault(); e.returnValue = ""; } });
}

// ---- Sessions: one row per session, from GET /api/sessions (the session index on the hub). The page merges nothing:
// it only joins each row to the fleet member that holds its conversation, for Held, Asks and Wrap up.
// The list refreshes when the tab opens, when the browser tab regains focus and after an action. It adds no interval.
// Open posts {key, target} and the server runs only its own opener on that machine; Copy never asks the server.
// S.hidden: the switch that shows sessions with no prompt and sessions a tool or agent started (the hub's `real`).
// S.find: the search of what was said, {q, rows, search} once the hub answered, for the words typed. S.unfolded: the
// fold keys opened by hand. S.found is the search by meaning, which goes over both.
const S = { data: null, machines: {}, self: "", q: "", renaming: null, card: null, busy: false, found: null, shown: 200, asked: new Map(),
  hidden: false, find: null, finding: "", unfolded: new Set() };
const SHOW_STEP = 200;
const HIDDEN_KEY = "fleet-session-hidden";
const FIND_MIN = 2;  // characters before the words are searched in every conversation
const FIND_WAIT = 350;  // ms after the last key
const listPath = () => "/api/sessions?limit=2000&hidden=" + (S.hidden ? "1" : "0");
const findPath = (q) => listPath() + "&find=" + encodeURIComponent(q);
const today = () => SF.todayOf(S.data && S.data.as_of ? new Date(S.data.as_of * 1000) : new Date());
const currentView = () => { const id = location.hash.slice(1); return VIEWS.some((v) => v.id === id) ? id : VIEWS[0].id; };
const smsg = (text, bad) => flash("s-msg", text, bad);
Object.assign(ICONS, {
  "mic": [["path", { d: "M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z" }], ["path", { d: "M19 10v2a7 7 0 0 1-14 0v-2" }], ["line", { x1: "12", x2: "12", y1: "19", y2: "22" }]],
  "bot": [["path", { d: "M12 8V4H8" }], ["rect", { width: "16", height: "12", x: "4", y: "8", rx: "2" }], ["path", { d: "M2 14h2" }], ["path", { d: "M20 14h2" }], ["path", { d: "M15 13v2" }], ["path", { d: "M9 13v2" }]],
  "briefcase": [["path", { d: "M16 20V4a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16" }], ["rect", { width: "20", height: "14", x: "2", y: "6", rx: "2" }]],
  "circle-dot": [["circle", { cx: "12", cy: "12", r: "10" }], ["circle", { cx: "12", cy: "12", r: "1" }]],
  "bell": [["path", { d: "M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" }], ["path", { d: "M10.3 21a1.94 1.94 0 0 0 3.4 0" }]],
  "circle-check": [["circle", { cx: "12", cy: "12", r: "10" }], ["path", { d: "m9 12 2 2 4-4" }]],
  "clock": [["circle", { cx: "12", cy: "12", r: "10" }], ["polyline", { points: "12 6 12 12 16 14" }]],
  "user": [["path", { d: "M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2" }], ["circle", { cx: "12", cy: "7", r: "4" }]],
  "funnel": [["polygon", { points: "22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3" }]],
  "smartphone": [["rect", { width: "14", height: "20", x: "5", y: "2", rx: "2", ry: "2" }], ["path", { d: "M12 18h.01" }]],
  "file-text": [["path", { d: "M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z" }], ["path", { d: "M14 2v4a2 2 0 0 0 2 2h4" }], ["path", { d: "M10 9H8" }], ["path", { d: "M16 13H8" }], ["path", { d: "M16 17H8" }]],
  "eye-off": [["path", { d: "M10.733 5.076a10.744 10.744 0 0 1 11.205 6.575 1 1 0 0 1 0 .696 10.747 10.747 0 0 1-1.444 2.49" }], ["path", { d: "M14.084 14.158a3 3 0 0 1-4.242-4.242" }], ["path", { d: "M17.479 17.499a10.75 10.75 0 0 1-15.417-5.151 1 1 0 0 1 0-.696 10.75 10.75 0 0 1 4.446-5.143" }], ["path", { d: "m2 2 20 20" }]],
  "sparkles": [["path", { d: "M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z" }]],
});
const obs = (r) => r.observed || {};
const stateOf = (r) => (obs(r).live === true ? obs(r).state || "unknown" : "");
const isLive = (r) => obs(r).live === true && !isStale(r);
const STATE_TIP = { busy: "Working on a turn", running: "Working on a turn", idle: "Between turns", waiting: "A prompt is open and waits for an answer", blocked: "Blocked on a permission", done: "Finished its turn", unknown: "Running; its state is not known", "": "Not running" };
const STATE_CLS = { busy: "ok", running: "ok", idle: "dimc", waiting: "warn", blocked: "bad", done: "dimc", unknown: "dimc", "": "none" };
const stateTip = (r) => (STATE_TIP[stateOf(r)] || stateOf(r)) + (obs(r).observed_at ? ", read " + hhmm(obs(r).observed_at) : ", never read");
const hiddenRow = (r) => !!(r.work && !r.cwd);  // a work session seen away from its machine: no folder, no prompt
const hhmm = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const pickLine = (r) => "@claude pick --open " + r.key;
const mInfo = (r) => ((S.data && S.data.machines) || {})[r.machine] || {};
const isStale = (r) => mInfo(r).reachable === false;
// A row's words: the hub's title (its name, or a short title made once when the name was a sentence), else a stand-in.
const label = (r) => (r.title ? r.title : r.name ? r.name : hiddenRow(r) ? "work session" : (r.first_prompt || "(no prompt yet)").slice(0, 30) + ((r.first_prompt || "").length > 30 ? "…" : ""));
const seenText = (r) => (r.updated ? ago(r.updated, S.data.as_of * 1000) : "");
const onPhone = (r) => String(r.owner).startsWith("phone:");
const ownerText = (r) => (onPhone(r) ? "phone" : r.owner);

// The fleet member that holds a row's conversation on its machine, or null. Members come from /api/members.
function memberOf(r) {
  const rows = (lastMembers && lastMembers.data.members) || [];
  return rows.find((m) => m.status === "alive" && (m.conversation || m.session_id) === r.conversation && (!m.machine || m.machine === r.machine)) || null;
}
const heldOf = (r) => ((memberOf(r) || {}).held || []);
const asksOf = (r) => ((memberOf(r) || {}).unanswered || []);

function targetsOf() {
  const out = [];
  for (const [m, i] of Object.entries(S.machines)) {
    if (!i.screen || i.screen === "none") continue;
    const ok = (((S.data && S.data.machines) || {})[m] || {}).reachable !== false;
    out.push({ id: m, label: "Open on " + m, ok, why: ok ? "" : m + " is not answering" });
  }
  out.push({ id: "copy", label: "Copy command", ok: true, why: "" });
  return out;
}
function openTarget() {
  const ts = targetsOf();
  let saved = null;
  try { saved = localStorage.getItem("fleet-open-target"); } catch (e) {}
  if (saved && ts.some((t) => t.id === saved && t.ok)) return saved;
  const ua = navigator.userAgent, screen = (kind) => Object.entries(S.machines).find(([, i]) => i.screen === kind);
  const g = /Android|iPhone|iPad/.test(ua) ? null : /Macintosh/.test(ua) ? screen("macos") : /Linux/.test(ua) ? screen("hyprland") : null;
  return g && ts.some((t) => t.id === g[0] && t.ok) ? g[0] : "copy";
}
function setOpenTarget(id) { try { localStorage.setItem("fleet-open-target", id); } catch (e) {} renderSessions(); }

async function sAct(path, body, okText) {
  try { const d = await post(path, body); smsg(okText || d.message || d.output || "Done."); await loadSessions(true); return d; }
  catch (e) { smsg(e.message, true); }
}
function openSession(r, btn) {
  const t = openTarget();
  if (t === "copy") { copy(pickLine(r), btn); return smsg("Copied. Run it in a terminal."); }
  return sAct("/api/sessions/open", { key: r.key, target: t }, "Opened " + label(r) + " on " + t + ".");
}
const canWrap = (r) => !!memberOf(r) && isLive(r);
const canForce = (r) => !memberOf(r) && isLive(r) && obs(r).where === "window" && obs(r).state === "idle" && !!obs(r).pid;
const wrapWhy = (r) => (canWrap(r) ? "Ask it to wrap up and leave" : isStale(r) ? r.machine + " is not answering" : !isLive(r) ? "Not running" : "Not in the fleet, so it cannot be told to leave");
const canDelete = (r) => !!r.ended && !isLive(r);
const deleteWhy = (r) => (canDelete(r) ? "Remove it from the list. The transcript is kept." : "Only a session that has ended can be deleted");
const canAsk = (r) => !isStale(r) && !(r.work && r.machine !== S.self);
const askWhy = (r) => (isStale(r) ? r.machine + " is not answering" : canAsk(r) ? "Ask a question about this session" : "A work session is read only on " + r.machine);
const canDescribe = (r) => !r.work && r.owner === r.machine && !isStale(r);
const describeWhy = (r) => (canDescribe(r) ? "Write a short description on " + r.machine : r.work ? "A work session is never described" : isStale(r) ? r.machine + " is not answering" : ownerText(r) + " owns it: open it first, then describe it");

// A button with an icon and a word. The word hides on a narrow screen (CSS). A confirm button asks once, in red.
function sbtn(ic, text, fn, o) {
  o = o || {};
  const b = el("button", { type: "button", class: "s-btn" + (o.cls ? " " + o.cls : ""), title: o.title || text, "aria-label": text, disabled: o.disabled }, icon(ic), el("span", { class: "w" }, text));
  if (o.confirm) b.addEventListener("click", () => {
    if (b.dataset.sure) return fn(b);
    b.dataset.sure = "1"; b.classList.add("confirming"); b.querySelector(".w").textContent = "Confirm"; b.title = "Press again to " + text.toLowerCase();
    setTimeout(() => { if (b.isConnected) { delete b.dataset.sure; b.classList.remove("confirming"); b.querySelector(".w").textContent = text; b.title = o.title || text; } }, 4000);
  });
  else b.addEventListener("click", () => fn(b));
  return b;
}

function renameBox(r, done) {
  const input = el("input", { class: "h-input s-rename", type: "text", value: r.name || "", placeholder: "Name", "aria-label": "Name of " + label(r) });
  const save = async () => {
    if (!input.value.trim()) return;
    S.renaming = null;
    await sAct("/api/sessions/rename", { key: r.key, name: input.value }, "Renamed.");
    done();
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") save(); else if (e.key === "Escape") { e.preventDefault(); S.renaming = null; done(); }
  });
  setTimeout(() => input.focus(), 0);
  return input;
}

function targetMenu(anchor) {
  document.querySelectorAll(".s-menu").forEach((m) => m.remove());
  const cur = openTarget();
  const menu = el("ul", { class: "s-menu", role: "menu" }, targetsOf().map((t) => {
    const li = el("li", { role: "menuitemradio", "aria-checked": t.id === cur ? "true" : "false", tabindex: t.ok ? "0" : "-1", class: (t.ok ? "" : "off ") + (t.id === cur ? "sel" : ""), title: t.why || t.label }, t.label);
    if (t.ok) { li.addEventListener("click", () => { menu.remove(); setOpenTarget(t.id); }); li.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") li.click(); }); }
    return li;
  }));
  anchor.parentNode.append(menu);
  const away = (e) => { if (!menu.contains(e.target) && e.target !== anchor) { menu.remove(); document.removeEventListener("click", away, true); } };
  setTimeout(() => document.addEventListener("click", away, true), 0);
  menu.querySelector('[tabindex="0"]').focus();
}

const remove = (r) => sAct("/api/sessions/delete", { key: r.key }, "Removed " + label(r) + ". The transcript is kept.").then((d) => { if (d && S.found) S.found.hits = S.found.hits.filter((h) => h.key !== r.key); renderSessions(); });

function rowActions(r) {
  const stale = isStale(r), t = openTarget();
  const open = sbtn("terminal", "Open", (b) => openSession(r, b), { cls: "primary", disabled: stale, title: stale ? r.machine + " is not answering, so it is not resumed anywhere else" : "Open: " + (targetsOf().find((x) => x.id === t) || {}).label });
  const more = el("button", { type: "button", class: "s-btn s-more primary", "aria-label": "Where to open", title: "Where to open", "aria-haspopup": "menu" }, icon("chevron-down"));
  more.addEventListener("click", () => targetMenu(more));
  // A row keeps only Open: Ask, Rename, Delete and the rest are in the card a tap on the row opens.
  return el("div", { class: "s-acts", "data-col": "acts" }, el("div", { class: "s-split" }, open, more));
}

const slot = (col, text, tip, kids) => el("div", { class: "s-c" + (text || (kids && kids.length) ? "" : " none"), "data-col": col, title: tip || (text ? "" : "Nothing here") }, kids || (text || "–"));

// One row. `item` is its fold ({key, rows}) in the day list; `sub` marks a row shown under an opened fold.
function sessionRow(r, item, sub) {
  const stale = isStale(r), state = stateOf(r), why = S.found ? (S.found.hits.find((h) => h.key === r.key) || {}).why : "";
  const dot = el("span", { class: "s-dot " + (STATE_CLS[state] || "dimc"), role: "img", "aria-label": stateTip(r) });
  const named = !!(r.title || r.name);
  const nameTip = why || (hiddenRow(r) ? "A work session: its details stay on its own machine"
    : named ? label(r) + (r.title_was ? "\nIt started: " + r.title_was : "") : "Not named yet. It started: " + (r.first_prompt || "(no prompt yet)").slice(0, 120));
  const nameCell = S.renaming === r.key && !S.card ? el("div", { class: "s-c s-name", "data-col": "name" }, renameBox(r, renderSessions))
    : el("div", { class: "s-c s-name" + (named ? "" : " standin"), "data-col": "name", title: nameTip + (r.hidden_why ? "\nHidden: " + r.hidden_why : "") }, label(r));
  const held = heldOf(r), asks = asksOf(r);
  const askLink = asks.length ? el("a", { href: "#foryou", title: asks.length + " unanswered, in For you" }, String(asks.length)) : null;
  const where = obs(r).live === true && obs(r).where && obs(r).where !== "none" ? obs(r).where : "";
  const n = item && !sub ? item.rows.length : 1;
  let foldCell;
  if (n > 1) {
    const open = S.unfolded.has(item.key);
    const fb = el("button", { type: "button", class: "s-fold", "aria-expanded": String(open), title: (open ? "Fold the " : "Show the ") + n + " sessions named " + label(r) + " on this day", "aria-label": n + " sessions named " + label(r) }, "×" + n);
    fb.addEventListener("click", () => { toggle(S.unfolded, item.key); renderSessions(); });
    foldCell = el("div", { class: "s-c", "data-col": "fold" }, fb);
  } else foldCell = el("div", { class: "s-c none", "data-col": "fold", title: "One session" }, "");
  const whenText = S.find || S.found ? SF.when(r, today()) : r.time || "";
  const whenTip = r.ended ? "Ended " + when(r.ended) : r.updated ? "Changed " + when(r.updated) : "";
  const row = el("div", { class: "s-row" + (stale ? " stale" : "") + (r.real === false ? " hid" : "") + (sub ? " sub" : ""), tabindex: "0", "data-key": r.key, "aria-label": label(r) },
    el("div", { class: "s-c", "data-col": "state", title: stateTip(r) }, dot),
    nameCell,
    foldCell,
    el("div", { class: "s-c", "data-col": "machine", title: stale ? r.machine + " not answering" + (mInfo(r).as_of ? ", read " + hhmm(mInfo(r).as_of) : "") : "The transcript is on " + r.machine }, machineMark(r.machine)),
    slot("account", r.account || "", r.account ? "Claude account " + r.account : "No account recorded"),
    r.owner === r.machine ? el("div", { class: "s-c none", "data-col": "owner", title: "Owned by " + r.machine + ", where its transcript is" }, "–")
      : el("div", { class: "s-c", "data-col": "owner", title: "Owned by " + r.owner }, chip(ownerText(r), onPhone(r) ? "" : "ghost")),
    slot("where", where, where ? "Runs in " + where : "Not running anywhere"),
    slot("folder", hiddenRow(r) ? "" : homeless(r.cwd), hiddenRow(r) ? "A work session: its folder stays on its own machine" : r.cwd),
    slot("seen", whenText, whenTip),
    slot("held", held.length ? String(held.length) : "", held.length ? "To-dos it holds" : "Holds no to-dos"),
    slot("asks", askLink ? "x" : "", askLink ? "" : "No unanswered asks", askLink ? [askLink] : null),
    rowActions(r));
  if (S.find && !S.found && r.hit && r.hit.line) row.append(hitLine(r.hit, S.find.search));
  const go = (e) => { if (!e.target.closest("button, a, input, .s-menu")) openCard(r.key); };
  row.addEventListener("click", go);
  row.addEventListener("keydown", (e) => { if ((e.key === "Enter" || e.key === " ") && e.target === row) { e.preventDefault(); openCard(r.key); } });
  return row;
}

// The line a search found, its matching words lit, with who said it: you or Claude.
function hitLine(hit, search, cls) {
  const who = hit.role === "assistant" ? ["bot", "Claude said"] : hit.role === "user" ? ["user", "You said"] : ["file-text", "In its " + (hit.field || "text")];
  return el("div", { class: cls || "s-hit", title: who[1] + (hit.at ? ", " + when(hit.at) : "") },
    el("span", { class: "s-hit-who", role: "img", "aria-label": who[1] }, sicon(who[0])),
    el("span", { class: "s-hit-text" }, ...SF.hitParts(hit.line, (search && search.words) || []).map((p) => (p.hit ? el("mark", {}, p.text) : p.text))));
}

// A search's own row first: it carries the hit, the line the card shows.
const rowByKey = (key) => (S.find ? S.find.rows.find((x) => x.key === key) : null) || (S.data ? S.data.rows.find((x) => x.key === key) : null) || null;

// ---- Filters: one row of facets over the list. Each facet is a set of values (empty: every value); a row shows
// when it matches every facet and the words typed. Each option counts the rows it would show with the other facets
// as they are, so a click never leads to an empty list unawares. The choice is kept in this browser.
const FILTER_KEY = "fleet-session-filters";
const F = { machine: new Set(), kind: new Set(), state: new Set(), named: false, since: "", account: new Set(), folder: "" };
const DAY = 86400;
const SINCE = [["1", "Today", 1], ["7", "7 days", 7], ["30", "30 days", 30]];
const KINDS = [["chat", "Chats", "message-square", "Sessions a person typed in"], ["voice", "Voice", "mic", "Claude Voice sessions, from the phone"],
  ["job", "Jobs", "briefcase", "Lungo's detached jobs"], ["worker", "Workers", "bot", "One-off claude -p calls a script made"]];
const STATES = [["open", "Open", "circle-dot", "Running now"], ["waiting", "Waiting", "bell", "Waiting on you: a prompt or a permission waits for an answer"],
  ["ended", "Ended", "circle-check", "Not running"]];
function loadFilters() {
  try {
    const v = JSON.parse(localStorage.getItem(FILTER_KEY) || "null");
    if (!v) return;
    for (const k of ["machine", "kind", "state", "account"]) if (Array.isArray(v[k])) F[k] = new Set(v[k]);
    // chats and voice was the default before the hub said which sessions are real chats; the hidden switch does that now
    if (F.kind.size === 2 && F.kind.has("chat") && F.kind.has("voice")) F.kind.clear();
    F.since = typeof v.since === "string" ? v.since : ""; F.folder = typeof v.folder === "string" ? v.folder : ""; F.named = v.named === true;
  } catch (e) {}
}
function saveFilters() {
  try { localStorage.setItem(FILTER_KEY, JSON.stringify({ machine: [...F.machine], kind: [...F.kind], state: [...F.state], since: F.since, account: [...F.account], folder: F.folder, named: F.named })); } catch (e) {}
}
const stateKey = (r) => (!isLive(r) ? "ended" : ["waiting", "blocked"].includes(stateOf(r)) ? "waiting" : "open");
// A row's project: ~/projects/<name> for a folder under it, else the folder itself; "" when it has none.
function projectOf(r) {
  if (!r.cwd || hiddenRow(r)) return "";
  const home = (S.data && S.data.home) || "";
  const c = home && (r.cwd === home || r.cwd.startsWith(home + "/")) ? "~" + r.cwd.slice(home.length) : r.cwd.replace(/^\/(home|Users)\/[^/]+/, "~");
  const m = c.match(/^~\/projects\/[^/]+/);
  return m ? m[0] : c;
}
const FACETS = {
  machine: (r) => F.machine.size === 0 || F.machine.has(r.machine),
  kind: (r) => F.kind.size === 0 || F.kind.has(r.kind),
  state: (r) => F.state.size === 0 || F.state.has(stateKey(r)),
  named: (r) => !F.named || !!(r.name && !hiddenRow(r)),
  since: (r) => !F.since || isLive(r) || S.data.as_of - r.updated <= Number(F.since) * DAY,
  account: (r) => F.account.size === 0 || F.account.has(r.account || ""),
  folder: (r) => !F.folder || projectOf(r) === F.folder,
};
function wordsMatch(r, q) {
  return !q || !!S.find || [r.name, hiddenRow(r) ? "" : r.first_prompt, hiddenRow(r) ? "" : r.last_prompt, hiddenRow(r) ? "" : r.cwd, r.description, r.machine, ownerText(r), obs(r).tmux, r.account].join(" ").toLowerCase().includes(q);
}
// The rows that pass every facet but `skip`, and the words: what a facet's options are counted against.
// What the facets work on: the hits of the search of what was said while one is shown, else the list.
const sourceRows = () => (S.find && S.find.q === S.q.trim() ? S.find.rows : S.data.rows);
function passing(skip) {
  const q = S.q.trim().toLowerCase();
  return sourceRows().filter((r) => wordsMatch(r, q) && Object.entries(FACETS).every(([k, f]) => k === skip || f(r)));
}
const filtersOn = () => F.machine.size + F.state.size + F.account.size + (F.named ? 1 : 0) + (F.since ? 1 : 0) + (F.folder ? 1 : 0) + (F.kind.size ? 1 : 0);

function visibleSessions() {
  if (S.found) return S.found.hits.map((h) => rowByKey(h.key)).filter(Boolean);
  return passing(null).sort(SF.byWhen);
}

function filterPic(key, fallback) {
  const img = el("img", { class: "fx-img", src: "/filter-" + key + ".webp", width: "22", height: "22", alt: "" });
  img.addEventListener("error", () => img.replaceWith(sicon(fallback)));
  return img;
}
function toggle(set, v) { set.has(v) ? set.delete(v) : set.add(v); }
function fbtn(opts) {  // one filter option: picture or icon, word, count; pressed when chosen
  const b = el("button", { type: "button", class: "fx-b" + (opts.n === 0 && !opts.on ? " zero" : ""), "aria-pressed": opts.on ? "true" : "false", title: opts.title || opts.word },
    opts.pic || (opts.icon ? sicon(opts.icon) : null), el("span", { class: "w" }, opts.word), el("span", { class: "fx-n" }, String(opts.n)));
  b.addEventListener("click", () => { opts.click(); saveFilters(); S.shown = SHOW_STEP; renderSessions(); });
  return b;
}
const countBy = (rows, key) => rows.reduce((m, r) => { const k = key(r); m.set(k, (m.get(k) || 0) + 1); return m; }, new Map());

function facetGroups() {
  const d = S.data, groups = [];
  // Machine: every machine the hub knows, with its picture and whether it answers
  const mRows = countBy(passing("machine"), (r) => r.machine);
  const names = [...new Set([...Object.keys(d.machines), ...mRows.keys()])].filter(Boolean).sort();
  groups.push(["machine", "Machine", names.map((m) => {
    const i = d.machines[m] || {}, down = i.reachable === false, stale = down || i.stale;
    const tip = [m + (down ? " is not answering" : i.reachable ? " answers" : ""), stale && i.as_of ? "read " + hhmm(i.as_of) : stale && i.reachable !== undefined ? "never read" : "", down && i.reason ? i.reason : ""].filter(Boolean).join(". ");
    const pic = el("span", { class: "fx-pic" }, picOnly(m),
      i.reachable !== undefined ? el("span", { class: "s-dot " + (down ? "bad" : stale ? "warn" : "ok") }) : null);
    return fbtn({ pic, word: m, n: mRows.get(m) || 0, on: F.machine.has(m), title: tip, click: () => toggle(F.machine, m) });
  })]);
  const kRows = countBy(passing("kind"), (r) => r.kind);
  groups.push(["kind", "Kind", KINDS.map(([k, w, ic, tip]) => fbtn({ pic: filterPic(k, ic), word: w, n: kRows.get(k) || 0, on: F.kind.has(k), title: tip, click: () => toggle(F.kind, k) }))]);
  const sRows = countBy(passing("state"), stateKey);
  groups.push(["state", "State", STATES.map(([k, w, ic, tip]) => fbtn({ pic: filterPic(k, ic), word: w, n: sRows.get(k) || 0, on: F.state.has(k), title: tip, click: () => toggle(F.state, k) }))]);
  const nRows = passing("named");
  groups.push(["named", "Name", [fbtn({ pic: filterPic("named", "pencil"), word: "Named", n: nRows.filter((r) => r.name && !hiddenRow(r)).length, on: F.named,
    title: "Only sessions with a name: hides “work session” and “(no prompt yet)”", click: () => { F.named = !F.named; } })]]);
  groups.push(["hidden", "Hidden", [hiddenSwitch()]]);
  const tRows = passing("since");
  groups.push(["since", "Changed", SINCE.map(([k, w, days]) => fbtn({ pic: filterPic("since", "clock"), word: w, n: tRows.filter((r) => isLive(r) || d.as_of - r.updated <= days * DAY).length, on: F.since === k,
    title: "Changed in the last " + (days === 1 ? "24 hours" : days + " days") + ", or open now", click: () => { F.since = F.since === k ? "" : k; } }))]);
  const aRows = countBy(passing("account"), (r) => r.account || "");
  const accts = [...aRows.keys()].sort((a, b) => (a === "") - (b === "") || a.localeCompare(b));
  groups.push(["account", "Account", accts.map((a) => fbtn({ icon: "user", word: a || "none", n: aRows.get(a), on: F.account.has(a), title: a ? "Claude account " + a : "No account recorded", click: () => toggle(F.account, a) }))]);
  // Folder: a menu of projects, most sessions first
  const fRows = countBy(passing("folder"), projectOf);
  const fOpts = [{ value: "", title: "Every folder" }, ...[...fRows.entries()].filter(([k]) => k).sort((a, b) => b[1] - a[1]).slice(0, 30).map(([k, n]) => ({ value: k, title: k, n }))];
  if (F.folder && !fRows.has(F.folder)) fOpts.push({ value: F.folder, title: F.folder, n: 0 });
  groups.push(["folder", "Folder", [fxMenu("Folder", F.folder, fOpts, (v) => { F.folder = v; }, filterPic("folder", "folder"))]]);
  return groups;
}
// The switch that shows the sessions the hub does not count as real chats: no prompt, or started by a tool or an
// agent (jobs, workers, Claude Voice, Lungo and dashboard workers). Off, the list and the search hold only real chats.
function hiddenSwitch() {
  const n = S.hidden ? sourceRows().filter((r) => r.real === false).length : S.find ? null : (S.data.counts || {}).hidden;
  const tip = "Sessions with no prompt, and sessions a tool or an agent started: jobs, workers, Claude Voice";
  const sw = toggleSwitch("Show hidden sessions", S.hidden, (v) => setHidden(v), false, { tip });
  return el("label", { class: "fx-hid" + (S.hidden ? " on" : ""), title: tip }, sicon("eye-off"), el("span", { class: "w" }, "Hidden"),
    n === null || n === undefined ? null : el("span", { class: "fx-n" }, String(n)), sw);
}
function setHidden(v) {
  S.hidden = !!v;
  try { localStorage.setItem(HIDDEN_KEY, S.hidden ? "1" : "0"); } catch (e) {}
  if (!S.hidden) F.kind.clear();
  S.shown = SHOW_STEP; S.find = null;
  saveFilters();
  loadSessions();
  if (S.q.trim().length >= FIND_MIN) runFind(S.q.trim());
}
// The picture alone, for a filter button; a machine without one gets nothing here (its name is the word).
function picOnly(m) {
  if (!/^[a-z0-9-]+$/.test(m) || NO_PICTURE.has(m)) return null;
  const img = el("img", { src: "/machine-" + m + ".webp", width: "24", height: "24", alt: "" });
  img.addEventListener("error", () => { NO_PICTURE.add(m); img.remove(); });
  return img;
}
function clearFilters() {
  F.machine.clear(); F.state.clear(); F.account.clear(); F.kind.clear(); F.since = ""; F.folder = ""; F.named = false;
  saveFilters(); S.shown = SHOW_STEP; renderSessions();
}
const MENU_FACETS = ["since", "account", "folder"];
const ROW_FACETS = ["machine", "kind", "state"];  // Kind only while hidden sessions show: else every row is a real chat
const shownFacet = (id) => id !== "kind" || S.hidden;  // the button groups on the filter line; Named and the menus sit by the search box
// A facet as one of the page's own menus (never the browser's): a choice sets the filter and redraws.
function fxMenu(label, value, options, set, lead) {
  const box = dropdown(label, value, options, (v) => { set(v); saveFilters(); S.shown = SHOW_STEP; renderSessions(); }, false, lead);
  box.classList.add("fx-dd");
  if (value && value !== "*") box.classList.add("on");  // "*" is every account: nothing is narrowed
  return box;
}
function menuOf(id, kids) {  // a facet's buttons as one menu: "Any …" first, then each option with its count
  if (id === "folder") return kids[0];
  const opts = kids.map((b) => ({ word: b.querySelector(".w").textContent, n: b.querySelector(".fx-n").textContent, on: b.getAttribute("aria-pressed") === "true" }));
  if (id === "since") {
    return fxMenu("Changed", F.since, [{ value: "", title: "Any time" }, ...SINCE.map(([k, w], i) => ({ value: k, title: w, n: opts[i].n }))], (v) => { F.since = v; }, filterPic("since", "clock"));
  }
  const cur = F.account.size === 1 ? [...F.account][0] : null;
  return fxMenu("Account", cur === null ? "*" : cur === "" ? "~none" : cur,
    [{ value: "*", title: "Every account" }, ...opts.map((o) => ({ value: o.word === "none" ? "~none" : o.word, title: o.word, n: o.n }))],
    (v) => { F.account.clear(); if (v !== "*") F.account.add(v === "~none" ? "" : v); }, sicon("user"));
}
function facetRow() {
  const all = facetGroups();
  const groups = all.filter(([id]) => ROW_FACETS.includes(id) && shownFacet(id)).map(([id, name, kids]) => el("div", { class: "fx-g", role: "group", "aria-label": name, "data-facet": id }, kids));
  const on = filtersOn();
  const clear = el("button", { type: "button", class: "fx-clear", title: "Back to every machine, account, folder and time", disabled: !on }, sicon("x"), el("span", { class: "w" }, "Clear filters"));
  clear.addEventListener("click", clearFilters);
  const named = all.find(([id]) => id === "named"), hid = all.find(([id]) => id === "hidden");
  document.getElementById("s-menus").replaceChildren(hid[2][0], el("div", { class: "fx-g", role: "group", "aria-label": "Name", "data-facet": "named" }, named[2]),
    ...all.filter(([id]) => MENU_FACETS.includes(id)).map(([id, , kids]) => menuOf(id, kids)), clear);
  const out = [...groups];
  if (S.data.index === "down") out.unshift(el("span", { class: "tag gone", title: S.data.reason || "The hub did not answer: this is the last list it gave" }, "index down"));
  return out;
}
// On a phone the facets live in a full card behind one button, with room for icon and word.
function openFilters() {
  const dlg = document.getElementById("s-filters");
  const draw = () => {
    const close = el("button", { type: "button", class: "ib", "aria-label": "Close", title: "Close" }, sicon("x"));
    close.addEventListener("click", () => dlg.close());
    const done = el("button", { type: "button", class: "s-btn primary big" }, sicon("check"), el("span", { class: "w" }, "Show " + visibleSessions().length));
    done.addEventListener("click", () => dlg.close());
    const clear = el("button", { type: "button", class: "s-btn big", disabled: !filtersOn() }, sicon("x"), el("span", { class: "w" }, "Clear"));
    clear.addEventListener("click", clearFilters);
    dlg.replaceChildren(el("div", { class: "s-card-head" }, el("h2", {}, "Filters"), close),
      ...facetGroups().filter(([id]) => shownFacet(id)).map(([id, name, kids]) => el("section", { class: "fx-sec", "data-facet": id }, el("h4", {}, name), el("div", { class: "fx-g" }, kids))),
      el("div", { class: "s-card-acts" }, done, clear));
  };
  dlg.redraw = draw;
  draw();
  if (!dlg.open) dlg.showModal();
}

function renderSessions() {
  if (!S.data) return;
  const rows = visibleSessions();
  headCount("n-sessions", rows.length);
  document.getElementById("s-strip").replaceChildren(...facetRow());
  const fb = document.getElementById("s-fbtn"), n = filtersOn() + (S.hidden ? 1 : 0);
  fb.replaceChildren(sicon("funnel"), el("span", { class: "w" }, "Filters"), n ? el("span", { class: "badge" }, String(n)) : "");
  const fd = document.getElementById("s-filters");
  if (fd.open && fd.redraw) fd.redraw();
  document.getElementById("s-clear").hidden = !S.found;
  const note = document.getElementById("s-found");
  const words = S.q.trim();
  note.hidden = !S.found && !words;
  if (S.found) note.textContent = (S.found.hits.length ? "Matches by meaning, best first: " + S.found.hits.length : "No description matches that") + " (" + S.found.described + " of " + S.found.total + " described)";
  else if (words) note.textContent = findNote(words, rows.length);
  const head = el("div", { class: "s-row s-head", "aria-hidden": "true" }, ...[["state", ""], ["name", "Name"], ["fold", ""], ["machine", "Machine"], ["account", "Account"], ["owner", "Owner"], ["where", "Where"], ["folder", "Folder"], ["seen", S.find || S.found ? "When" : "Time"], ["held", "Held"], ["asks", "Asks"], ["acts", ""]].map(([c, t]) => el("div", { class: "s-c", "data-col": c }, t)));
  const shown = rows.slice(0, S.shown);
  const more = rows.length > S.shown ? el("button", { type: "button", class: "act more" }, "Show " + Math.min(SHOW_STEP, rows.length - S.shown) + " more of " + (rows.length - S.shown)) : null;
  if (more) more.addEventListener("click", () => { S.shown += SHOW_STEP; renderSessions(); });
  let body;
  if (S.found || S.find) body = shown.map((r) => sessionRow(r));
  else body = SF.dayGroups(shown, today()).flatMap((g) => [
    el("div", { class: "s-day", role: "heading", "aria-level": "4" }, el("span", {}, g.heading), el("span", { class: "fx-n", title: g.count + (g.count === 1 ? " session" : " sessions") + (g.items.length < g.count ? ", " + g.items.length + " rows after folding repeats" : "") }, String(g.count))),
    ...g.items.flatMap((it) => [sessionRow(it.row, it), ...(it.rows.length > 1 && S.unfolded.has(it.key) ? it.rows.slice(1).map((r) => sessionRow(r, it, true)) : [])])]);
  const none = S.find || S.found ? "Nothing said in any session matches that." : "No sessions match.";
  document.getElementById("s-rows").replaceChildren(...[rows.length ? el("div", { class: "s-list" }, head, body) : empty("terminal", none), more].filter(Boolean));
}

// The line over the list while words are typed: searching, or what the search of every conversation found.
function findNote(words, n) {
  if (words.length < FIND_MIN) return "Type " + FIND_MIN + " letters to search what was said.";
  if (!S.find) return "Searching what was said in every session…";
  const m = (S.find.search && S.find.search.machines) || {};
  const gaps = Object.entries(m).filter(([, v]) => v && v.complete === false).map(([k, v]) => k + (v.reason ? " (" + v.reason + ")" : ""));
  return n + (n === 1 ? " session said " : " sessions said ") + "“" + words + "”" + (gaps.length ? ". Not searched in full: " + gaps.join(", ") : "");
}

// The search of what was said: GET /api/sessions?find=, on the hub. Only the answer for the words in the box is kept.
async function runFind(q) {
  S.finding = q;
  try {
    const d = await getJSON(findPath(q));
    if (S.finding !== q || S.q.trim() !== q) return;
    S.find = { q, rows: d.rows || [], search: d.search || { words: q.split(/\s+/) } };
    S.shown = SHOW_STEP;
    renderSessions();
    if (S.card) { const dlg = document.getElementById("s-card"); if (dlg.open) renderCard(); }
  } catch (e) { if (S.finding === q) smsg("Search: " + e.message, true); }
}

function planOf(r) {
  const m = mInfo(r), where = obs(r).where;
  if (isStale(r)) return r.machine + " is not answering" + (m.as_of ? ", read " + hhmm(m.as_of) : "") + ". It may still be running there, so it is not resumed anywhere else.";
  if (isLive(r) && where === "tmux") return "Attach to the tmux session " + obs(r).tmux + " on " + r.machine + ".";
  if (isLive(r) && where === "bg") return "Attach to the background session on " + r.machine + ".";
  if (isLive(r) && where === "window") return memberOf(r) ? "Ask it to wrap up, wait until it has left, then resume it in tmux on " + r.machine + "." : "It runs in a plain window on " + r.machine + " (pid " + obs(r).pid + ") and cannot be taken over until that window closes.";
  if (onPhone(r) && !r.work && r.kind !== "job" && r.kind !== "worker") return "The phone has it: it is taken to " + r.machine + " first, then resumed there in tmux.";
  return "Resume it in a new tmux session on " + r.machine + (hiddenRow(r) ? "." : ", in " + r.cwd + ".");
}

// When a session stopped, in words: running now, or the day and time it ended (else last changed).
function leftText(r) {
  if (isLive(r)) return (stateOf(r) || "running") + " now";
  if (!r.day) return "";
  const back = Math.round((SF.parseDay(today()) - SF.parseDay(r.day)) / 86400000);
  const words = back <= 0 ? "today" : back === 1 ? "yesterday" : back < 7 ? SF.heading(r.day, today()) : SF.when(r, today());
  return (r.ended ? "ended " : "last changed ") + (r.time ? r.time + " " : "") + words;
}

function openCard(key, asking) {
  S.card = key; S.renaming = null;
  const dlg = document.getElementById("s-card");
  renderCard();
  if (!dlg.open) dlg.showModal();
  if (asking) { const q = document.getElementById("s-ask"); if (q) q.focus(); }
}
function closeCard() { S.card = null; S.renaming = null; const dlg = document.getElementById("s-card"); if (dlg.open) dlg.close(); }

// Ask runs on the row's own machine. What was typed and what came back are kept per row, so a redraw loses nothing.
function askBox(r) {
  const kept = S.asked.get(r.key) || { q: "", a: "", cls: "", busy: false };
  S.asked.set(r.key, kept);
  const q = el("input", { type: "text", id: "s-ask", class: "h-input", placeholder: "Ask a question about this session", "aria-label": "Question about " + label(r), autocomplete: "off" });
  q.value = kept.q;
  q.addEventListener("input", () => { kept.q = q.value; });
  const go = () => {
    if (!q.value.trim() || kept.busy || !canAsk(r)) return;
    Object.assign(kept, { busy: true, cls: "dim", a: "Reading the transcript on " + r.machine });
    const redraw = () => { if (S.card === r.key) renderCard(); };
    redraw();
    post("/api/sessions/ask", { key: r.key, question: kept.q }).then((d) => Object.assign(kept, { cls: "", a: d.answer }),
      (e) => Object.assign(kept, { cls: "bad", a: e.message })).finally(() => { kept.busy = false; redraw(); });
  };
  q.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); go(); } });
  return [el("div", { class: "h-ask" }, q, sbtn("message-circle-question", "Ask", go, { disabled: kept.busy || !canAsk(r), title: askWhy(r) })),
    el("div", { class: "h-answer " + kept.cls, role: "status" }, kept.a)];
}

function describe(r, b) {
  b.disabled = true;
  smsg("Describing " + label(r) + " on " + r.machine + ".");
  return sAct("/api/sessions/describe", { key: r.key }, "Described " + label(r) + ".").then(() => { if (S.card === r.key) renderCard(); });
}

function renderCard() {
  const dlg = document.getElementById("s-card"), r = rowByKey(S.card);
  if (!r) return closeCard();
  const stale = isStale(r), o = obs(r), state = stateOf(r);
  const title = S.renaming === r.key ? renameBox(r, renderCard) : el("h2", {}, label(r));
  const fact = (k, v) => (v === "" || v === null || v === undefined ? null : [el("dt", {}, k), el("dd", {}, v)]);
  const quote = (head, text) => (text ? el("div", { class: "s-about" }, el("h4", {}, head), el("p", {}, text)) : null);
  const sel = dropdown("Where Open goes", openTarget(), targetsOf().map((t) => ({ value: t.id, title: t.label, disabled: !t.ok })),
    (v) => { try { localStorage.setItem("fleet-open-target", v); } catch (e) {} renderSessions(); renderCard(); });
  sel.classList.add("s-target");
  const close = el("button", { type: "button", class: "ib", "aria-label": "Close", title: "Close" }, icon("x"));
  close.addEventListener("click", closeCard);
  const member = memberOf(r), held = heldOf(r), asks = asksOf(r);
  const typing = document.activeElement && document.activeElement.id === "s-ask";
  const hit = S.find && !S.found && r.hit && r.hit.line ? r.hit : null;
  dlg.replaceChildren(...[
    el("div", { class: "s-card-head" }, title, close),
    // Where it left off: the first ask, the last answer and when it ended, then Open.
    el("p", { class: "s-left" }, ...[machineMark(r.machine), r.account ? el("span", { class: "tag" }, sicon("user"), r.account) : null, el("span", { class: "s-ended" }, leftText(r))].filter(Boolean)),
    hit ? el("div", { class: "s-about" }, el("h4", {}, "Found"), hitLine(hit, S.find.search, "s-hit big")) : null,
    quote("First ask", r.first_prompt),
    quote("Last answer", r.last_answer),
    el("div", { class: "s-card-acts s-open" }, sel, sbtn("terminal", "Open", (b) => openSession(r, b), { cls: "primary big", disabled: stale, title: stale ? r.machine + " is not answering, so it is not resumed anywhere else" : "Open: " + planOf(r) })),
    el("p", { class: "s-plan" }, el("strong", {}, "Open: "), planOf(r)),
    el("hr", { class: "s-rule" }),
    el("div", { class: "s-card-chips" }, el("span", { class: "tag" }, "owner: " + ownerText(r)), pill(!state ? "left" : STATE_CLS[state] || "dimc", state || "not running"), o.live && o.where && o.where !== "none" ? el("span", { class: "tag" }, o.where) : null, r.kind !== "chat" ? el("span", { class: "tag" }, r.kind) : null, r.real === false ? el("span", { class: "tag ghost", title: r.hidden_why || "" }, "hidden: " + (r.hidden_by || "")) : null, r.work ? el("span", { class: "tag" }, "work") : null, member ? el("span", { class: "tag" }, "fleet member") : null, stale ? el("span", { class: "tag gone" }, "not answering") : o.stale && o.observed_at ? el("span", { class: "tag ghost" }, "as of " + hhmm(o.observed_at)) : null),
    el("div", { class: "s-card-acts" },
      sbtn("log-out", "Wrap up", () => sAct("/api/sessions/stop", { key: r.key }, "Asked " + label(r) + " to wrap up."), { cls: "big", confirm: true, disabled: !canWrap(r), title: wrapWhy(r) }),
      sbtn("pencil", "Rename", () => { S.renaming = r.key; renderCard(); }, { cls: "big" }),
      sbtn("sparkles", "Describe", (b) => describe(r, b), { cls: "big", disabled: !canDescribe(r), title: describeWhy(r) }),
      sbtn("copy", "Copy", (b) => { copy(pickLine(r), b); }, { cls: "big", title: "Copy " + pickLine(r) }),
      sbtn("copy", "Copy resume", (b) => { copy("claude --resume " + r.sid, b); }, { cls: "big", title: "Copy claude --resume " + r.sid + ", to run on " + r.machine }),
      sbtn("trash-2", "Delete", () => remove(r).then(() => { if (!rowByKey(r.key)) closeCard(); }), { cls: "big", confirm: true, disabled: !canDelete(r), title: deleteWhy(r) }),
      canForce(r) ? sbtn("circle-stop", "Force stop", () => sAct("/api/sessions/stop", { key: r.key, force: true }, "Stopped pid " + o.pid + "."), { cls: "big danger", confirm: true, title: "Idle plain window, not in the fleet: end pid " + o.pid + " (SIGTERM)" }) : null),
    el("hr", { class: "s-rule" }),
    ...askBox(r),
    quote("Description", r.description),
    el("dl", { class: "s-facts" },
      fact("Folder", hiddenRow(r) ? "" : r.cwd), fact("tmux session", o.tmux), fact("pid", o.pid ? String(o.pid) : ""),
      fact("Started", r.started ? when(r.started) : ""), fact("Changed", r.updated ? when(r.updated) : ""),
      fact("Ended", r.ended ? when(r.ended) + (r.end_reason ? " (" + r.end_reason + ")" : "") : ""),
      fact("Voice topic", r.topic ? r.topic.id : ""),
      fact("Held to-dos", held.length ? held.map((t) => "#" + t.id + " " + t.title).join(", ") : ""), fact("Unanswered", asks.length ? asks.length + " in For you" : ""),
      fact("Continues", (r.chain || []).length > 1 ? (r.chain.length - 1) + " earlier session" + (r.chain.length > 2 ? "s" : "") : ""),
      fact("Id", r.sid)),
    quote("Last ask", r.last_prompt !== r.first_prompt ? r.last_prompt : ""),
    r.title_was ? quote("Named from", r.title_was) : null,
  ].filter(Boolean));
  if (typing) { const q = document.getElementById("s-ask"); if (q) q.focus(); }
}

async function loadMachines() {
  try {
    const d = await getJSON("/api/machines");
    S.machines = d.machines; S.self = d.self;
    const tab = document.querySelector('#tabs button[data-view="profiles"]');
    if (tab) { tab.replaceChildren(sicon(VIEW_ICONS.profiles), el("span", { class: "w" }, "Profiles on " + d.self)); tab.title = "Profiles on " + d.self; }
    document.getElementById("p-where").textContent = "Folders on " + d.self;
    renderSessions();
  } catch (e) { smsg("Machines: " + e.message, true); }
}

async function loadSessions(fresh) {
  if (S.busy) return;
  S.busy = true;
  if (S.data && !fresh) renderSessions();  // the last rows first, each with the time it was read
  try {
    const asked = listPath();
    const d = await getJSON(asked + (fresh ? "&fresh=1" : ""));
    if (asked !== listPath()) return;  // the hidden switch moved while it was read: its own load follows
    S.data = d;
    renderSessions();
    const dlg = document.getElementById("s-card");
    if (dlg.open && S.card && !S.renaming && !(document.activeElement && document.activeElement.id === "s-ask")) renderCard();
  } catch (e) { smsg("Sessions: " + e.message, true); }
  finally { S.busy = false; }
}
function initSessions() {
  const q = document.getElementById("s-q");
  try { S.hidden = localStorage.getItem(HIDDEN_KEY) === "1"; } catch (e) {}
  let wait = null;
  const findSoon = (now) => {
    clearTimeout(wait);
    const words = S.q.trim();
    if (words.length < FIND_MIN) { S.finding = ""; return; }
    if (now) runFind(words); else wait = setTimeout(() => runFind(words), FIND_WAIT);
  };
  q.addEventListener("input", () => { S.q = q.value; S.found = null; S.find = null; S.shown = SHOW_STEP; renderSessions(); findSoon(false); });
  loadFilters();
  document.getElementById("s-fbtn").addEventListener("click", openFilters);
  document.getElementById("s-clear").addEventListener("click", () => { clearTimeout(wait); S.found = null; S.find = null; S.finding = ""; S.q = ""; q.value = ""; smsg(""); renderSessions(); q.focus(); });
  document.getElementById("s-filter").addEventListener("submit", (e) => { e.preventDefault(); findSoon(true); });
  document.getElementById("s-meaning").addEventListener("click", () => {
    const text = q.value.trim();
    if (!text) return;
    const b = document.getElementById("s-meaning");
    b.disabled = true; smsg("Reading the descriptions, about 10 seconds");
    post("/api/sessions/search", { query: text }).then((d) => { S.found = d; S.shown = SHOW_STEP; smsg(""); renderSessions(); },
      (err) => smsg(err.message, true)).finally(() => { b.disabled = false; });
  });
  const dlg = document.getElementById("s-card");
  dlg.addEventListener("click", (e) => { if (e.target === dlg) closeCard(); });
  dlg.addEventListener("close", () => { S.card = null; S.renaming = null; });
}

function renderNotices(lists) {
  const seen = new Map();
  // A machine that does not answer already shows as a red dot on its filter button, with the reason in its
  // tooltip, so its "machine X: unreachable" notice is not repeated as a banner.
  const unreachable = (n) => n.machine && /^machine \S+: unreachable\b/.test(n.text || "");
  for (const l of lists) for (const n of (l && l.notices) || []) if (!unreachable(n)) seen.set(n.text, n);
  document.getElementById("notices").replaceChildren(...[...seen.values()].map((n) => el("div", { class: "notice" }, n.text)));
}

async function getJSON(path) {
  const r = await fetch(path, { cache: "no-store" });
  if (!r.ok) {
    let why = "";
    try { why = (await r.json()).error || ""; } catch (e) {}
    throw new Error(why || path + " " + r.status);
  }
  return r.json();
}

let busy = false;
async function refresh(withInbox) {
  if (busy) return;
  busy = true;
  const stamp = document.getElementById("stamp");
  try {
    const [m, t] = await Promise.all([getJSON("/api/members"), getJSON("/api/todos")]);
    const now = Date.now();
    renderMembers(m, now); renderTodos(t, now); renderNotices([m, t]);
    loadInbox();
    stamp.className = "live"; stamp.title = "Refreshed every " + REFRESH / 1000 + " s";
    stamp.textContent = "Live, updated " + new Date(now).toLocaleTimeString();
  } catch (e) {
    stamp.className = "down"; stamp.textContent = "Cannot reach the server (" + e.message + "), retrying";
  } finally { busy = false; }
}

function showView(id) {
  if (id === "history") id = "sessions";  // an old bookmark: the history is part of Sessions
  if (!VIEWS.some((v) => v.id === id)) id = VIEWS[0].id;
  if (id === "sessions") loadSessions();
  if (id === "profiles" && !P.data) loadProfiles();
  if (id === "tools" && typeof loadTools === "function") loadTools();  // tools.js loads after this file
  if (id === "skills" && typeof loadSkills === "function") loadSkills();  // so does skills.js
  document.querySelectorAll(".view").forEach((s) => (s.hidden = s.dataset.view !== id));
  if (id !== "foryou") setBadge(Y.open || 0);
  document.querySelectorAll("#tabs button").forEach((b) => (b.dataset.view === id ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current")));
}

function start() {
  document.querySelectorAll(".head-ic[data-icon]").forEach((s) => s.replaceWith(sicon(s.dataset.icon, "head-svg")));
  document.querySelector(".logo").append(sicon("users"));
  initSessions();
  initProfiles();
  initTodoForm();
  const tabs = document.getElementById("tabs");
  VIEWS.forEach((v) => tabs.append(el("button", { type: "button", "data-view": v.id, title: v.label, "aria-label": v.label }, sicon(VIEW_ICONS[v.id]), el("span", { class: "w" }, v.label))));
  tabs.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => { location.hash = b.dataset.view; }));
  addEventListener("hashchange", () => showView(location.hash.slice(1)));
  showView(location.hash.slice(1));
  loadMachines();
  refresh();
  setInterval(() => { if (!document.hidden) refresh(); }, REFRESH);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { refresh(); if (currentView() === "sessions") loadSessions(); } });
}
start();
