// The icon picker page at /s/icons/: Library, Draw and Requests (design 7 and 8).
//
// Everything arrives as items on this one session: `req-<id>` (written by the CLI and the worker),
// `status` (the worker's one line about itself), and the page writes `ans-<id>`, `selection` and,
// for a draw it files itself, `req-<id>` with approved:"page". The library's files come from the
// mount `lib/` (library.json, catalog.json, consumers, the 128 px files and the drafts).
// The page keeps no secret and calls no Gemini: a worker on the library's machine does that.
// The logic with no DOM is icons-core.js, tested under node.
(function () {
  "use strict";
  // webcompanion injects this file as <script type="module" src="assets/icons.js">, and a module
  // has no document.currentScript: find the tag by its src, or icons-core.js is asked for one
  // folder too high and the page never starts.
  const self = document.currentScript ||
    Array.from(document.scripts || []).find((s) => /(^|\/)icons\.js([?#]|$)/.test(s.getAttribute("src") || ""));
  const here = self && self.src ? new URL(".", self.src).href : "";
  const wc = window.WebCompanion;
  const api = wc.api;

  function load(tag, attrs) {
    return new Promise((resolve, reject) => {
      const el = document.createElement(tag);
      Object.assign(el, attrs, { onload: resolve, onerror: reject });
      document.head.appendChild(el);
    });
  }

  async function boot() {
    if (!window.IconsCore) await load("script", { src: here + "icons-core.js" });
    const styled = [...document.querySelectorAll("link")].some((l) => /icons\.css/.test(l.getAttribute("href") || ""));
    if (!styled) await load("link", { rel: "stylesheet", href: here + "icons.css" });
    start();
  }

  function start() {
    const C = window.IconsCore;
    const root = document.querySelector("[data-wc-root]") || document.body;
    document.title = "Icons";

    // ---- small helpers ----------------------------------------------------------------------
    const E = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
    const PATHS = {
      search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>', x: '<path d="M6 6l12 12M18 6L6 18"/>',
      check: '<path d="M5 12.5l4.5 4.5L19 7"/>', send: '<path d="M21 3L10 14"/><path d="M21 3l-7 18-4-7-7-4z"/>',
      skip: '<path d="M5 5l9 7-9 7z"/><path d="M19 5v14"/>', copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 012-2h9"/>',
      target: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/>', pencil: '<path d="M4 20l1-4L16 5l3 3L8 19z"/>',
      grid: '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
      list: '<path d="M8 7h12M8 12h12M8 17h12M4 7h.01M4 12h.01M4 17h.01"/>', filter: '<path d="M4 6h16M7 12h10M10 18h4"/>',
      lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 018 0v3"/>', upload: '<path d="M12 16V4M7 9l5-5 5 5M5 20h14"/>',
      image: '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="9" cy="10" r="1.6"/><path d="M21 16l-5-5-8 8"/>',
      minus: '<path d="M5 12h14"/>', plus: '<path d="M12 5v14M5 12h14"/>', ext: '<path d="M14 4h6v6M20 4l-9 9M18 14v5H5V6h5"/>',
      alert: '<path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17h.01"/>', undo: '<path d="M9 7L4 12l5 5"/><path d="M4 12h10a6 6 0 010 8"/>',
      spark: '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/>', chevron: '<path d="M9 6l6 6-6 6"/>',
      gauge: '<path d="M12 14l4-4M3.3 19a10 10 0 1117.4 0z"/>', zap: '<path d="M13 2L3 14h9l-1 8 10-12h-9z"/>', dollar: '<path d="M12 1v22M17 5H9.5a3.5 3.5 0 000 7h5a3.5 3.5 0 010 7H6"/>',
      calendar: '<path d="M3 4h18v18H3zM16 2v4M8 2v4M3 10h18"/>', clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>', user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0116 0"/>',
      shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/>', bell: '<path d="M18 8a6 6 0 10-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 01-3.4 0"/>',
      power: '<path d="M12 2v10M18.4 6.6a9 9 0 11-12.8 0"/>', pause: '<path d="M6 4h4v16H6zM14 4h4v16h-4z"/>', play: '<path d="M6 3l14 9-14 9z"/>',
      sliders: '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>', trend: '<path d="M3 17l6-6 4 4 8-8M15 7h6v6"/>',
    };
    const I = (n, extra) => `<svg class="i ${extra || ""}" viewBox="0 0 24 24" aria-hidden="true">${PATHS[n] || ""}</svg>`;
    const FAMILY_VAR = { "Gemini glossy": "--f-glossy", "Gemini clay": "--f-clay", "Fluent 3D": "--f-fluent", "Noto 3D": "--f-noto", "Noto flat": "--f-flat" };
    const famDot = (f) => `var(${FAMILY_VAR[f] || "--faint"})`;
    const LICENCE_URL = {
      "Fluent 3D": "https://github.com/microsoft/fluentui-emoji/blob/1ffb34c752ecf5d402f04cfb4b392c77f57c54bc/LICENSE",
      "Noto 3D": "https://github.com/googlefonts/noto-emoji/blob/99701e07d3d1fe1bdbcdb14964547f0fd592966f/LICENSE",
      "Noto flat": "https://github.com/googlefonts/noto-emoji/blob/41e31b110b4eb929dffb410264694a06205b7ad7/LICENSE",
    };
    const LANG_NAME = { en: "English", el: "Greek", es: "Spanish", fr: "French", it: "Italian" };
    const SIZES = [24, 48, 72, 128];
    const PAGE = 240;
    const imgUrl = (file) => api.BASE + "mounts/lib/" + String(file).split("/").map(encodeURIComponent).join("/");
    const hex4 = () => { const a = new Uint8Array(2); crypto.getRandomValues(a); return [...a].map((b) => b.toString(16).padStart(2, "0")).join(""); };

    // ---- state ------------------------------------------------------------------------------
    const S = {
      tab: "library", items: {}, status: null, requests: [], lib: null, libError: "",
      q: "", family: "", group: "", size: 72, shown: PAGE, shortlist: false,
      selected: null, sheet: false, slotKey: null, picks: {}, reqOpen: false, filterOpen: false, local: {},
      similar: null, retire: null, toast: null, reqCard: null,
      draw: { sub: "words", subject: "", english: "", style: "glossy", n: 4, refs: [], reqId: null, refOpen: false, refQ: "", keep: null, redo: false, note: "", force: false, drag: false },
    };
    const pageHash = window.__ICONS_PAGE_HASH || "";
    let route0 = null;

    const reqById = (id) => S.requests.find((r) => r.id === id) || null;
    const openReqs = () => S.requests.filter((r) => C.isOpen(r) && !C.tooNew(r));

    // ---- transport --------------------------------------------------------------------------
    async function put(anchor, body) {
      try {
        await api.fetchJSON("items/" + anchor, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
        S.items[anchor] = { body };
        derive();
        return true;
      } catch (e) {
        toast("Could not save: " + e.message);
        return false;
      }
    }
    let refetchTimer = null;
    function refetchSoon() {
      clearTimeout(refetchTimer);
      refetchTimer = setTimeout(refetchItems, 60);
    }
    async function refetchItems() {
      try {
        S.items = await api.fetchJSON("items");
      } catch (_) { return; }
      const v = ((S.items.status || {}).body || {}).version;
      if (S.lib && v && S.lib.loadedFor && v !== S.lib.loadedFor) loadLibrary();
      derive();
      checkReplies();
      paintAll();
    }
    function derive() {
      const st = S.items.status;
      S.status = st ? (st.body || st) : null;
      S.requests = C.requestsFrom(S.items);
    }

    async function cached(name, version) {
      const url = "mounts/lib/" + name;
      const key = `icons-${version || "none"}`;
      try {
        if (window.caches && version) {
          const c = await caches.open(key);
          const hit = await c.match(url);
          if (hit) return await hit.json();
          const r = await fetch(api.BASE + url);
          if (!r.ok) throw new Error(name + ": " + r.status);
          c.put(url, r.clone());
          return await r.json();
        }
      } catch (e) { if (/: \d+$/.test(e.message)) throw e; }
      return api.fetchJSON(url);
    }
    async function loadLibrary() {
      try {
        const library = await api.fetchJSON("mounts/lib/library.json");
        const version = (S.status && S.status.version) || library.version;
        const catalog = await cached("catalog.json", version);
        let consumers = [], uses = {};
        try { consumers = await api.fetchJSON("mounts/lib/consumers.json"); } catch (_) {}
        try { uses = await api.fetchJSON("mounts/lib/build/uses.json"); } catch (_) {}
        const list = Array.isArray(catalog) ? catalog : catalog.entries || catalog;
        const index = C.indexPictures(list);
        S.lib = { library, catalog: list, index, consumers, uses, loadedFor: (S.status && S.status.version) || null, byRef: new Map(list.map((e) => [e.ref, e])) };
        S.libError = "";
      } catch (e) {
        S.libError = e.message;
      }
      paintAll();
    }

    // ---- derived views ----------------------------------------------------------------------
    function results() {
      if (!S.lib) return [];
      if (S.shortlist && S.slotKey) return C.visiblePictures(S.lib.index, { query: S.slotKey, family: S.family, group: S.group }).slice(0, 12);
      return C.visiblePictures(S.lib.index, { query: S.q, family: S.family, group: S.group });
    }
    const activeReq = () => (route0 && route0.request ? reqById(route0.request.id) || route0.request : null);
    function picksFor(req) {
      if (!req) return {};
      if (!S.picks[req.id]) S.picks[req.id] = { ...((req.answer && req.answer.picks) || {}) };
      return S.picks[req.id];
    }
    const entryFor = (ref) => (S.lib && S.lib.byRef.get(ref)) || null;

    // ---- painting ---------------------------------------------------------------------------
    const el = document.createElement("div");
    el.className = "app";
    root.replaceChildren(el);
    el.innerHTML = `<div class="page"><div id="hdr"></div><div id="ban"></div><div id="view"></div></div><div id="toast"></div>`;
    const $ = (id) => el.querySelector("#" + id);

    function paintAll() {
      checkStale();
      paintHeader();
      paintBanners();
      paintView();
      paintToast();
      paintDialog();
      el.classList.toggle("sheet", S.sheet && S.tab === "library");
      el.classList.toggle("b-sheet", !!S.bsheet && S.tab === "budget");
    }

    function paintHeader() {
      const open = openReqs().length;
      const tab = (id, icon, word) => `<button class="tab" role="tab" data-tab="${id}" aria-selected="${S.tab === id}" aria-label="${word}${id === "requests" && open ? `, ${open} open` : ""}">${I(icon)}<span class="w">${word}</span>${id === "requests" && open ? `<span class="badge">${open}</span>` : ""}</button>`;
      const chips = C.headerChips(S.status, S.lib && S.lib.library, nowMs()).map((c) => {
        if (c.kind === "test") return `<span class="chip test keep" title="${E(c.text)}">${I("alert")}<span class="w">${E(c.text)}</span></span>`;
        const keep = c.dot || c.keep ? " keep" : "";
        const meter = c.pct != null ? `<span class="pm" aria-hidden="true"><i style="width:${c.pct}%"></i></span>` : "";
        const body = `${c.dot ? '<span class="dot"></span>' : ""}<span class="${c.dot || c.keep ? "w" : ""}">${E(c.text)}</span>${meter}`;
        const cls = `chip ${c.kind === "plain" ? "" : c.kind}${keep}`;
        return c.text === "Paused" ? `<button class="${cls}" data-b="switchcard" title="Drawing is paused">${body}</button>` : `<span class="${cls}"${c.title ? ` title="${E(c.title)}"` : ""}>${body}</span>`;
      }).join("");
      $("hdr").innerHTML = `<header class="top"><div class="brand"><span class="mark">${I("spark")}</span><span class="w">Icons</span></div>
        <nav class="tabs" role="tablist">${tab("library", "grid", "Library")}${tab("draw", "pencil", "Draw")}${tab("requests", "list", "Requests")}${tab("budget", "gauge", "Budget")}</nav>
        <div class="chips">${chips}</div></header>`;
    }

    function paintBanners() {
      const list = C.banners(S.status, S.requests, pageHash, nowMs());
      $("ban").innerHTML = list.map((b, i) => {
        const act = b.action === "push" ? `<button class="btn" data-act="push">Push</button>`
          : b.action === "reload" ? `<button class="btn" data-act="reload">Reload</button>`
          : b.action === "open-approvals" ? `<button class="btn" data-act="approvals">Open</button>`
          : b.action === "resume" ? `<button class="btn" data-b="resume">${I("play")}<span class="w">Resume</span></button>`
          : b.action === "raise" ? `<button class="btn" data-b="raise-limit" data-bk="${E(b.limit)}">${I("gauge")}<span class="w">Raise ${E(b.period)} cap</span></button>`
          : b.action === "ask-off" ? `<button class="btn" data-b="askoff">${I("x")}<span class="w">Turn off</span></button>`
          : b.action === "draw-anyway" && S.tab === "draw" ? `<button class="btn conf" data-b="banner-draw">${I("check")}<span class="w">Draw anyway</span></button>` : "";
        const copy = b.copy ? `<code>${E(b.copy)}</code><button class="btn" data-act="copy" data-text="${E(b.copy)}">${I("copy")}<span class="w">Copy</span></button>` : "";
        const lines = b.lines && b.lines.length ? `<pre class="lines">${E(b.lines.join("\n"))}</pre>` : "";
        return `<div class="ban ${b.tone}" role="status" data-ban="${i}"${b.kind ? ` data-kind="${b.kind}"` : ""}>${b.spin ? '<span class="spin"></span>' : I(b.kind === "paused" || b.kind === "blocked" || b.kind === "unreadable" ? "x" : "alert")}<span class="bt">${E(b.text)}</span>${copy}${act}${lines}</div>`;
      }).join("");
    }

    function paintView() {
      const v = $("view");
      const key = S.tab;
      if (v.dataset.tab !== key) { v.dataset.tab = key; v.innerHTML = ""; }
      if (key === "library") paintLibrary(v);
      else if (key === "draw") paintDraw(v);
      else if (key === "budget") paintBudget(v);
      else paintRequests(v);
    }

    // ---- Library ----------------------------------------------------------------------------
    function famChips(counts) {
      const total = S.lib ? S.lib.catalog.length : 0;
      const fams = C.FAMILIES.concat((S.lib ? [...new Set(S.lib.catalog.map((e) => e.family))] : []).filter((f) => !C.FAMILIES.includes(f)));
      const one = (id, label, n, color) => `<button class="fam" data-fam="${E(id)}" aria-pressed="${S.family === id}">${color ? `<i style="background:${color}"></i>` : ""}${E(label)} <em>${(n || 0).toLocaleString("en-US")}</em></button>`;
      return one("", "All", counts.all == null ? total : counts.all) + fams.filter((f) => !S.lib || S.lib.catalog.some((e) => e.family === f)).map((f) => one(f, f, counts[f] || 0, famDot(f))).join("");
    }

    function searchRowHtml() {
      const groups = S.lib ? [...new Set(S.lib.catalog.map((e) => e.group).filter(Boolean))].sort() : [];
      return `<div class="searchrow${S.filterOpen ? " fopen" : ""}" id="srow">
        <div class="search">${I("search")}<input id="q" type="search" placeholder="Search in any language" aria-label="Search" autocomplete="off" value="${E(S.q)}"><button class="clear" id="qclear" aria-label="Clear search" ${S.q ? "" : "hidden"}>${I("x")}</button></div>
        <div class="fams" id="fams"></div>
        <select class="sel grpsel" id="grp" aria-label="Group"><option value="">Group: All</option>${groups.map((g) => `<option value="${E(g)}"${g === S.group ? " selected" : ""}>${E(g)}</option>`).join("")}</select>
        <div class="seg" role="group" aria-label="Preview size">${SIZES.map((n) => `<button data-size="${n}" aria-pressed="${S.size === n}">${n}</button>`).join("")}</div>
        <button class="filterbtn" id="fbtn" aria-label="Filters" aria-expanded="${S.filterOpen}">${I("filter")}</button></div>`;
    }

    function reqBannerHtml(req) {
      const picks = picksFor(req);
      const slots = C.slotsOf(req, picks);
      const done = slots.filter((s) => s.ref).length;
      const sent = C.sentState(req);
      const n = req.want || slots.length;
      const slotHtml = slots.map((s) => {
        const e = s.ref ? entryFor(s.ref) : null;
        const hits = S.lib && req.asks ? C.searchPictures(S.lib.index.filter((p) => !p.picture.retired), s.key).length : null;
        const st = s.ref ? `<span class="st ok">${I("check")}<span class="w">Picked</span></span>` : hits === 0 ? `<span class="st none">${I("alert")}<span class="w">no match</span></span>` : `<span class="st hit">${hits == null ? "" : `${hits} hit${hits === 1 ? "" : "s"}`}</span>`;
        const dsl = C.drawState(S.status, nowMs());
        const draw = !s.ref && hits === 0 ? `<button class="dr" data-draw="${E(s.key)}" ${dsl.enabled ? "" : "disabled"}>${dsl.label === "Draw anyway" ? "Draw anyway..." : "Draw it..."}</button>` : `<span class="dr off">.</span>`;
        return `<button class="slot" data-slot="${E(s.key)}" aria-pressed="${S.slotKey === s.key}" aria-label="${E(s.label)}${s.ref ? ", picked " + E(s.ref) : ", not picked"}">
          <span class="th${e ? "" : " empty"}">${e ? `<img src="${imgUrl(e.file128 || e.file)}" alt="">` : ""}</span>
          <span><span class="a">${E(s.label)}</span><span class="r">${E(s.ref || "not picked")}</span></span>${st}${draw}</button>`;
      }).join("");
      const sentHtml = sent === "sent" ? `<div class="sent">${I("check")}Sent. The session has it.</div>`
        : sent === "saved" ? `<div class="sent saved">${I("alert")}<span>saved, nobody waiting: the session will read it with <code>icons pick --resume ${E(req.id)}</code></span></div>` : "";
      return `<section class="req${S.reqOpen ? " open" : ""}" aria-label="Open request ${E(req.id)}">
        <button class="pill" id="pill" aria-expanded="${S.reqOpen}">${I("list")}<span>Pick ${n}</span><span class="c">${done}/${slots.length}</span></button>
        <div class="req-head"><span class="id">${E(req.id)}</span><span class="for">${E(req.for || req.text || "")}</span>
          <span class="chip from">from ${E(req.from || "session")}</span><span class="chip want">pick ${n}</span>
          <span class="count">${done} of ${slots.length} picked</span>
          <button class="btn primary" id="usepicks" ${done && !sent ? "" : "disabled"}>${I("send")}<span>Use ${done || ""} pick${done === 1 ? "" : "s"}</span></button>
          <button class="btn" id="skip">${I("skip")}<span class="w">Skip</span></button></div>
        <div class="slots">${slotHtml}</div>${sentHtml}</section>`;
    }

    function tileHtml(p, req) {
      const picks = req ? picksFor(req) : {};
      const picked = req && Object.values(picks).includes(p.ref);
      const src = imgUrl(S.size === 128 ? p.file128 || p.file : p.file || p.file128);
      return `<button class="t" data-ref="${E(p.ref)}" aria-pressed="${S.selected === p.ref}" aria-label="${E(p.name)}, ${E(p.family)}">
        <span class="box"><img src="${src}" alt="" loading="lazy" decoding="async"><span class="fd" style="background:${famDot(p.family)}"></span>
        ${picked ? `<span class="pk">${I("check")}</span>` : ""}${p.new ? '<span class="nw">new</span>' : ""}</span><span class="nm">${E(p.name)}</span></button>`;
    }

    function gridHtml(list, req) {
      if (S.libError) return `<div class="empty-note">${I("alert")}Library not found (${E(S.libError)}). Run <code>icons up</code> on the machine that holds it.</div>`;
      if (!S.lib) return `<div class="empty-note">Loading the library...</div>`;
      if (!list.length) {
        const q = S.shortlist && S.slotKey ? S.slotKey : S.q;
        return `<div class="empty-note">${I("search")}<span>No icon matches <b>${E(q)}</b>.</span>${q ? `<button class="btn primary" data-draw="${E(q)}">${I("pencil")}Draw "${E(q)}"...</button>` : ""}</div>`;
      }
      const shown = list.slice(0, S.shown);
      const more = list.length > shown.length ? `<button class="btn more" id="more">Show ${Math.min(PAGE, list.length - shown.length)} more of ${(list.length - shown.length).toLocaleString("en-US")}</button>` : "";
      let close = "";
      if (S.similar && S.similar.of === S.selected && S.similar.list.length) {
        close = `<div class="sec"><b>Close to this one</b>${S.similar.list.length} icons</div><div class="grid s${S.size}" style="--sz:${S.size}px">${S.similar.list.map((p) => tileHtml(p, req)).join("")}</div><div class="sec" style="margin-top:18px"><b>${S.shortlist ? "Shortlist for " + E(S.slotKey) : S.q ? "Results" : "All icons"}</b>${list.length.toLocaleString("en-US")} icons</div>`;
      } else {
        const title = S.shortlist && S.slotKey ? `Shortlist for ${E(S.slotKey)}` : S.q ? `Results for ${E(S.q)}` : "All icons";
        close = `<div class="sec"><b>${title}</b>${list.length.toLocaleString("en-US")} icons</div>`;
      }
      return `${close}<div class="grid s${S.size}" style="--sz:${S.size}px" id="grid">${shown.map((p) => tileHtml(p, req)).join("")}</div>${more}`;
    }

    function cardHtml(e, req) {
      const dark = e.tone === "light" ? "low contrast on dark" : e.tone === "dark" ? "low contrast on light" : "";
      const used = (S.lib.uses || {})[e.ref] || [];
      const url = LICENCE_URL[e.family];
      const lang = S.cardLang && (e.keywords || {})[S.cardLang] ? S.cardLang : Object.keys(e.keywords || {})[0] || "en";
      const src = imgUrl(e.file128 || e.file);
      const mini = (px) => `<img src="${src}" width="${px}" height="${px}" alt="">`;
      const restricted = e.redistribute && e.redistribute !== "any";
      const useBtn = req ? `<button class="btn primary" data-act="use">${I("check")}<span>Use</span></button>` : `<button class="btn primary" data-act="copyref">${I("copy")}<span>Copy ref</span></button>`;
      const copyBtn = req ? `<button class="btn" data-act="copyref">${I("copy")}<span>Copy ref</span></button>` : "";
      const retireBtn = e.retired ? `<button class="btn" data-act="restore">${I("undo")}<span>Restore</span></button>` : `<button class="btn danger" data-act="retire">${I("x")}<span>Retire</span></button>`;
      const rbox = S.retire && S.retire.ref === e.ref ? retireBoxHtml(e) : "";
      return `<aside class="card" aria-label="${E(e.ref)}"><button class="sheetclose" id="sheetclose" aria-label="Close">${I("x")}</button>
        <h2>${E(e.ref)}${e.new ? '<span class="badge">new</span>' : ""}${e.retired ? '<span class="chip warn">retired</span>' : ""}</h2>
        <div class="acts">${useBtn}<button class="btn" data-act="variants">${I("pencil")}<span>Draw variants</span></button>${copyBtn}<button class="btn" data-act="close">${I("target")}<span>Close to this</span></button></div>
        <div class="pv"><div class="l"><img src="${src}" width="128" height="128" alt=""><small>on light</small></div><div class="d"><img src="${src}" width="128" height="128" alt=""><small>on dark</small></div></div>
        ${dark ? `<div class="warnrow"><i></i>${dark}</div>` : ""}
        <div class="minis"><div class="l">${mini(24)}${mini(32)}${mini(64)}</div><div class="d">${mini(24)}${mini(32)}${mini(64)}</div></div>
        <dl class="facts"><dt>name</dt><dd>${E(e.name)}</dd><dt>group</dt><dd>${E(e.group || "")}</dd><dt>family</dt><dd>${E(e.family)}</dd><dt>style</dt><dd>${E(e.style || "")}</dd>
          <dt>keywords</dt><dd><div class="ktabs">${Object.keys(e.keywords || {}).map((l) => `<button data-klang="${l}" aria-pressed="${l === lang}">${l}</button>`).join("")}</div>${E(((e.keywords || {})[lang] || []).join(", "))}</dd>
          <dt>sizes</dt><dd>${E((e.sizes || []).join(", "))}</dd><dt>licence</dt><dd>${E(e.licence || "")}</dd>
          <dt>sha256</dt><dd class="m">${E(String(e.sha256 || "").slice(0, 12))}${e.sha256 ? "..." : ""}</dd>
          <dt>origin</dt><dd>${E(e.origin ? [e.origin.how, e.origin.from || e.origin.model].filter(Boolean).join(" ") : "")}</dd>
          <dt>used by</dt><dd>${used.length ? used.map(E).join(", ") : "nobody yet"}</dd></dl>
        <div class="lic">${restricted ? `${I("lock")}<span>in apps only</span>` : ""}${url ? `<a href="${url}" target="_blank" rel="noopener">${I("ext")} Open licence</a>` : ""}${retireBtn}</div>${rbox}</aside>`;
    }

    function retireBoxHtml(e) {
      const used = (S.lib.uses || {})[e.ref] || [];
      const opts = C.similarPictures(S.lib.index, e.ref, 12);
      return `<div class="retire" role="alert"><b>Used by ${E(used.join(", "))}. Replace it first.</b>
        <label>Replace with <select class="sel" id="repl" style="width:100%">${opts.map((o) => `<option value="${E(o.ref)}">${E(o.ref)}</option>`).join("")}</select></label>
        <div class="row"><button class="btn danger" data-act="retire-replace">Retire and replace</button><button class="btn" data-act="retire-cancel">Cancel</button></div></div>`;
    }

    function paintLibrary(v) {
      if (!v.querySelector("#srow")) {
        v.innerHTML = `${searchRowHtml()}<div id="reqzone"></div><div class="body" id="body"><div class="main" id="main"></div><div id="cardzone"></div></div>
          <footer class="footer" id="foot"></footer>`;
      }
      const req = activeReq();
      const list = results();
      const counts = S.lib ? C.familyCounts(S.lib.index, S.shortlist && S.slotKey ? S.slotKey : S.q) : { all: 0 };
      v.querySelector("#fams").innerHTML = famChips(counts);
      const qi = v.querySelector("#q");
      if (qi.value !== S.q) qi.value = S.q; // a slot or a link sets the words; typing already has
      v.querySelector("#qclear").hidden = !S.q;
      v.querySelectorAll("[data-size]").forEach((b) => b.setAttribute("aria-pressed", String(+b.dataset.size === S.size)));
      v.querySelector("#srow").classList.toggle("fopen", S.filterOpen);
      v.querySelector("#reqzone").innerHTML = req ? reqBannerHtml(req) : "";
      const sel = S.selected ? entryFor(S.selected) : null;
      v.querySelector("#body").classList.toggle("nocard", !sel);
      v.querySelector("#main").innerHTML = gridHtml(list, req);
      v.querySelector("#cardzone").innerHTML = sel ? cardHtml(sel, req) : "";
      const total = S.lib ? S.lib.catalog.length : 0;
      const q = S.shortlist && S.slotKey ? S.slotKey : S.q;
      v.querySelector("#foot").innerHTML = `<span class="notr">Not here?</span><button class="btn primary" data-draw="${E(q)}">${I("pencil")}<span>Draw ${q ? `"${E(q)}"` : "a new icon"}...</span></button>
        <span class="sp"></span><span class="meta">${total.toLocaleString("en-US")} icons &nbsp; ${C.LANGS.join(" ")}</span>`;
    }

    // ---- Draw -------------------------------------------------------------------------------
    const D = () => S.draw;
    function nearHtml(subject) {
      if (!S.lib || subject.trim().length < 2) return "";
      const near = C.searchPictures(S.lib.index.filter((p) => !p.picture.retired), subject).slice(0, 4).map((m) => m.picture);
      if (!near.length) return "";
      return `<div><div class="lab">Already here? <span class="sub">${near.length} close match${near.length === 1 ? "" : "es"}, found as you type</span></div>
        <div class="nlist">${near.map((p) => `<button class="nrow" data-open-ref="${E(p.ref)}"><img src="${imgUrl(p.file)}" alt=""><span class="rf">${E(p.ref)}</span><span class="fmini"><i style="background:${famDot(p.family)}"></i><span class="w">${E(p.family)}</span></span></button>`).join("")}</div></div>`;
    }
    function takenIds(style) {
      if (!S.lib) return new Set();
      return new Set(S.lib.catalog.filter((e) => e.style === style).map((e) => e.ref.split("/")[1]));
    }
    function namePrevHtml() {
      const d = D();
      if (!d.subject.trim()) return `<span class="rule">The id comes from an English name.</span>`;
      const needEn = C.needsEnglishName(d.subject);
      const name = needEn ? d.english : d.subject;
      const k = C.keepId(name, takenIds(d.style));
      const field = needEn ? `<input class="in" id="english" placeholder="English name, e.g. pocket watch" value="${E(d.english)}" aria-label="English name">` : "";
      return `${field}<div class="idprev">${k.id ? `<span class="mono">${d.style}/${E(k.id)}</span><span class="chip ${k.why ? "warn" : "ok"}">${k.why ? E(k.why) : `free in ${d.style}`}</span>` : `<span class="why warn">${I("alert")}English name needed</span>`}</div>`;
    }
    function spendHtml() {
      const s = S.status || {};
      if (!s.cap) return "";
      const month = new Date().toISOString().slice(0, 7);
      const usd = s.month_usd != null ? `, ${C.money(s.month_usd, s.measured ? 1 : null)}` : "";
      return `<div class="spend"><span>today <b>${s.today || 0}</b> of ${s.cap} images</span><span>this month <b>${s.month_images || 0}</b> images${usd}</span>
        <a class="lnk" href="${api.BASE}mounts/lib/spend/${month}.jsonl" target="_blank" rel="noopener">spend log ${I("ext")}</a></div>`;
    }
    function drawBlocked() {
      const s = S.status || {};
      if (s.worker === false) return `worker is down, ${S.requests.filter((r) => r.state === "queued").length} requests wait`;
      if (s.key === false && s.draw !== "fake" && !(s.budget && s.budget.backend === "fake")) return "no key on " + (s.home || "main");
      if (s.budget) { const ds = C.drawState(s, nowMs()); if (!ds.enabled) return ds.why || "drawing is off"; }
      else if (s.cap && s.today + D().n > s.cap) return `${s.today} of ${s.cap} images used today`;
      if (s.dirty) return "library tree is not clean";
      return "";
    }
    function formHtml() {
      const d = D();
      const blocked = drawBlocked();
      const needEn = C.needsEnglishName(d.subject);
      const nameOk = !!C.keepId(needEn ? d.english : d.subject, takenIds(d.style)).id;
      const usd = C.estimateUsd(d.n, S.status && S.status.measured ? S.status.per_image : null);
      const words = `<div><label class="lab" for="subject">Subject</label><textarea class="in" id="subject" rows="2" placeholder="pocket watch" aria-describedby="rule">${E(d.subject)}</textarea>
          <div class="rule" id="rule">No brands, logos or real people.</div></div>
        <div id="near">${nearHtml(d.subject)}</div>
        <div><div class="lab">Style</div><div class="styles">${["glossy", "clay"].map((s) => `<button class="stile" data-style="${s}" aria-pressed="${d.style === s}"><span class="sw ${s}"></span>${s === "glossy" ? "Glossy" : "Clay"}</button>`).join("")}</div></div>
        <div><div class="lab">Count</div><div class="step"><button class="btn sq" data-n="-1" aria-label="Fewer" ${d.n <= 1 ? "disabled" : ""}>${I("minus")}</button><span class="n" aria-live="polite">${d.n}</span><button class="btn sq" data-n="1" aria-label="More" ${d.n >= 4 ? "disabled" : ""}>${I("plus")}</button></div></div>
        <div><div class="lab">Reference</div><div class="refs">${d.refs.map((r) => { const e = entryFor(r); return `<button class="th" data-unref="${E(r)}" title="Remove ${E(r)}">${e ? `<img src="${imgUrl(e.file)}" alt="${E(r)}">` : E(r.slice(-6))}</button>`; }).join("")}
          <button class="btn" id="reflib">${I("image")}<span>From library</span></button><label class="btn" tabindex="0">${I("upload")}<span>Upload</span><input type="file" id="refup" accept="image/png,image/jpeg,image/webp" hidden></label></div>
          <div class="rule">${d.refs.length ? "" : d.style === "clay" ? "none chosen: clay sends its own reference" : "none chosen"}</div>${refChooserHtml()}</div>
        <div><div class="lab">Name preview</div><div id="nameprev">${namePrevHtml()}</div></div>
        <div class="drawrow"><button class="btn primary big" id="draw" ${d.subject.trim() && nameOk && !blocked ? "" : "disabled"}>${I("pencil")}<span>${C.drawState(S.status, nowMs()).label === "Draw anyway" ? "Draw anyway" : `Draw ${d.n}`}</span></button>
          <span class="cost">${C.isFakeDraw(S.status) ? `<span class="chip test">${E(C.TEST_CHIP)}</span>` : C.money(usd, S.status && S.status.measured ? S.status.per_image : null)}</span></div>
        ${blocked ? `<span class="why bad">${I("alert")}${E(blocked)}</span>` : ""}${spendHtml()}`;
      const add = `<div class="drop${d.drag ? " over" : ""}" id="drop">${I("upload")}<b>Drop a picture drawn elsewhere</b><span>Same cutout, same results area.</span>
          <label class="btn" tabindex="0">${I("image")}<span>Choose a file</span><input type="file" id="addup" accept="image/png,image/jpeg,image/webp" hidden></label></div>
        <div class="rule">No brands, logos or real people.</div>`;
      return `<div class="subseg" role="group"><button data-sub="words" aria-pressed="${d.sub === "words"}">${I("pencil")}<span class="w">Draw from words</span></button><button data-sub="add" aria-pressed="${d.sub === "add"}">${I("upload")}<span class="w">Add a picture</span></button></div>${d.sub === "words" ? words : add}`;
    }
    function refChooserHtml() {
      const d = D();
      if (!d.refOpen || !S.lib) return "";
      const hits = d.refQ.trim() ? C.searchPictures(S.lib.index.filter((p) => !p.picture.retired), d.refQ).slice(0, 6).map((m) => m.picture) : [];
      return `<div style="margin-top:8px"><input class="in" id="refq" placeholder="Search for a reference" value="${E(d.refQ)}" aria-label="Search for a reference"><div class="nlist" style="margin-top:6px">${hits.map((p) => `<button class="nrow" data-addref="${E(p.ref)}"><img src="${imgUrl(p.file)}" alt=""><span class="rf">${E(p.ref)}</span><span class="fmini">${d.refs.includes(p.ref) ? I("check") : ""}</span></button>`).join("")}</div></div>`;
    }

    function approvalCard(r) {
      const s = S.status || {};
      const per = (s.by_from || {})[r.from] || null;
      const am = C.approvalModel(r);
      const ds = C.drawState(s, nowMs());
      const off = s.worker === false || (s.key === false && s.draw !== "fake" && !(s.budget && s.budget.backend === "fake"))
        || (s.budget ? !ds.enabled : ((per && per.today + r.n > per.cap) || (s.cap && s.today + r.n > s.cap)));
      const usd = C.estimateUsd(r.n || 4, s.measured ? s.per_image : null);
      const numbers = am.numbers ? `<span class="why ${am.level === "confirm" ? "warn" : ""}" data-numbers>${I("alert")}${E(am.numbers)}</span>` : "";
      const acts = am.mode === "confirm"
        ? `<button class="btn conf" data-b="req-confirm" data-bk="${E(r.id)}" ${off ? "disabled" : ""}>${I("check")}<span>Confirm</span></button><button class="btn" data-b="req-cancel" data-bk="${E(r.id)}">Cancel</button>`
        : `<button class="btn ${am.atConfirm ? "conf" : "primary"}" data-approve="${E(r.id)}" ${off ? "disabled" : ""}>${I("pencil")}<span>${am.atConfirm ? "Approve" : `Draw ${r.n || 4}`}</span></button><button class="btn" data-dismiss="${E(r.id)}">Dismiss</button>`;
      return `<div class="askcard" data-askcard="${E(r.id)}" data-needs="${E(r.needs || "approval")}"><h3>${E(r.text || "")} <span class="chip">${E(r.style || "")}</span></h3>
        <dl class="facts"><dt>asked by</dt><dd>${E(r.from || "")}</dd><dt>request</dt><dd class="m">${E(r.id)}</dd><dt>cost</dt><dd>${r.n || 4} images, ${C.isFakeDraw(s, r) ? E(C.TEST_CHIP) : C.money(usd, s.measured ? s.per_image : null)}</dd><dt>for</dt><dd>${E(r.for || "")}</dd></dl>
        ${per ? `<span class="why ${per.today >= per.cap ? "warn" : ""}">from ${E(r.from)}: ${per.today} of ${per.cap} images today</span>` : ""}${numbers}
        <div class="acts">${acts}</div></div>`;
    }

    function candidatesHtml(r) {
      const cands = r.candidates || [];
      const total = r.n || cands.length || 4;
      const d = D();
      const sel = d.keep && d.keep.n;
      if (r.state === "queued" || r.state === "working") {
        const cells = Array.from({ length: total }, (_, i) => {
          const c = cands.find((x) => x.n === i + 1);
          return c ? `<div class="cand"><div class="tray"><img src="${imgUrl(c.file)}" alt="Candidate ${i + 1}"><span class="num">${i + 1}</span></div></div>`
            : `<div class="cand"><div class="tray busy"><div class="spin" role="status" aria-label="Drawing"></div><span class="num">${i + 1}</span></div></div>`;
        }).join("");
        const secs = Math.max(0, Math.round((Date.now() - Date.parse(r.started || r.created)) / 1000));
        return `<div class="prog"><b>${r.state === "queued" ? "queued" : `${cands.length} of ${total}`}</b>${C.isFakeDraw(S.status, r) ? `<span class="chip test">${E(C.TEST_CHIP)}</span>` : ""}<span class="bar"><i style="width:${Math.round((cands.length / total) * 100)}%"></i></span><span class="mono" id="elapsed">${secs} s</span></div><div class="cands">${cells}</div>`;
      }
      return `<div class="cands" role="group" aria-label="Candidates">${cands.map((c) => {
        const tone = C.clearTone(c);
        return `<button class="cand${c.flag ? " flagged" : ""}" data-cand="${c.n}" aria-pressed="${sel === c.n}"><span class="tray"><img src="${imgUrl(c.file)}" alt="Candidate ${c.n}"><span class="num">${c.n}</span>${sel === c.n ? `<span class="tick">${I("check")}</span>` : ""}</span>
          <span class="crow">${c.fake || r.backend === "fake" ? `<span class="chip test">Test drawing, no cost</span>` : ""}<span class="clr ${tone}">${tone === "bad" ? I("alert") : ""}${c.clear.toFixed(2)}${c.flag === "tile" ? " !" : ""}</span>${c.flag === "tile" ? '<span class="clr bad">drew a tile</span>' : ""}</span></button>`;
      }).join("")}</div>`;
    }

    function keepFormHtml(r) {
      const d = D();
      const k = d.keep;
      const cand = (r.candidates || []).find((c) => c.n === k.n);
      const src = cand ? imgUrl(cand.file) : "";
      const name = k.name;
      const kid = C.keepId(name, takenIds(r.style || d.style));
      const blockers = C.keepBlockers({ candidate: cand, id: kid.id, keywords: k.keywords, force: d.force });
      const lang = k.lang;
      const row = (cls, px) => `<div class="pvr ${cls}">${[24, 32, 64].map((p) => `<img src="${src}" width="${p}" height="${p}" alt="">`).join("")}</div>`;
      const kwTabs = C.LANGS.map((l) => {
        const n = (k.keywords[l] || []).length;
        return `<button class="kt${n ? "" : " bad"}" data-kl="${l}" aria-pressed="${lang === l}" aria-label="${LANG_NAME[l]}, ${n} keywords">${l} <b>${n}</b></button>`;
      }).join("");
      const kws = (k.keywords[lang] || []).map((w, i) => `<span class="kw">${E(w)}<button data-kdel="${i}" aria-label="Remove ${E(w)}">${I("x")}</button></span>`).join("");
      const flagged = cand && cand.flag === "tile";
      const noSuggest = !(r.suggest && r.suggest.keywords && (r.suggest.keywords[lang] || []).length) && !(k.keywords[lang] || []).length;
      return `<div class="prevs" aria-label="Candidate ${k.n} small">${row("lt")}${row("dk")}</div>
        ${flagged ? `<div class="flagbox">${I("alert")}<div><b>Candidate ${k.n} drew a tile</b><span>Keep is off for it. <label><input type="checkbox" id="force" ${d.force ? "checked" : ""}> Keep anyway</label></span></div></div>` : ""}
        <div class="kform"><div class="krow"><label class="lab" for="kname">Name</label><div><input class="in" id="kname" value="${E(name)}"><div class="idprev" style="margin-top:6px">${kid.id ? `<span class="mono">${E(r.style || d.style)}/${E(kid.id)}</span>${kid.why ? `<span class="chip warn">${E(kid.why)}</span>` : ""}` : `<span class="why warn">${I("alert")}English name needed</span>`}</div></div></div>
          <div class="krow"><label class="lab" for="kgroup">Group</label><input class="in" id="kgroup" value="${E(k.group)}"></div>
          <div class="krow"><div class="lab">Keywords</div><div class="kwb"><div class="kts" role="group" aria-label="Keyword language">${kwTabs}</div>
            <div class="kp">${kws}<input class="kw-add" id="kadd" placeholder="add a word" aria-label="Add a keyword in ${LANG_NAME[lang]}"></div>${noSuggest ? `<span class="why bad">${I("alert")}suggestion failed: type one</span>` : ""}</div></div></div>
        ${blockers.length ? `<span class="why warn" id="blockers">${I("alert")}${E(blockers.join(". "))}</span>` : ""}
        <div class="kact"><button class="btn primary big" id="keep" ${blockers.length ? "disabled" : ""}>${I("check")}<span>Keep image ${k.n}</span></button><button class="btn" id="redo">${I("undo")}<span>Redo with a note...</span></button><button class="btn danger" id="discard">Discard all</button></div>
        ${d.redo ? `<div><label class="lab" for="note">Note for the redo</label><textarea class="in" id="note" rows="2" placeholder="thinner hands">${E(d.note)}</textarea><div style="margin-top:8px"><button class="btn primary" id="redogo">Redo with this note</button></div><div class="rule">Candidate ${k.n} goes along as a reference.</div></div>` : ""}`;
    }

    function resultsHtml() {
      const d = D();
      const approvals = S.requests.filter((r) => r.state === "awaiting-approval" && r.kind === "draw");
      const r = d.reqId ? reqById(d.reqId) : null;
      if (!r) {
        const last = S.requests.filter((x) => (x.kind === "draw" || x.kind === "add") && x.state === "kept").slice(0, 3);
        const idle = last.length ? `<div><div class="lab">Last drawings</div><div class="lrows">${last.map((x) => { const f = x.kept && x.kept.file; return `<div class="lrow" style="grid-template-columns:52px 260px minmax(0,1fr) 70px"><span>${f ? `<img src="${imgUrl(f)}" alt="">` : ""}</span><span class="mono">${E(x.kept ? x.kept.ref : "")}</span><span class="subj">${E(x.text || "")}</span><span class="dim">${C.age(x.created)}</span></div>`; }).join("")}</div></div>`
          : `<div class="empty-draw">${I("pencil")}<div><b>Nothing drawn yet</b><span>Type a subject and press Draw.</span></div></div>`;
        return `${approvals.map(approvalCard).join("")}${idle}`;
      }
      const head = `<div class="rh"><div class="meta2"><span class="id">${E(r.id)}</span><span>${E(r.text || "")}${r.style ? ` (${E(r.style)})` : ""}</span><span class="st ${C.stateTone(r.state)}">${E(r.state)}</span></div><button class="btn quiet" id="closeres">${I("x")}<span class="w">Close</span></button></div>`;
      const f = C.failure(r);
      if (r.state === "awaiting-approval") return head + approvalCard(r);
      if (r.state === "kept") {
        const ref = r.kept && r.kept.ref;
        return `${head}<div class="kept">${I("check")}<div><b>Kept as <span class="mono">${E(ref)}</span></b><span class="mono">commit ${E(r.kept && r.kept.commit)} ${r.kept && r.kept.pushed === false ? "waits to be pushed" : "pushed"}</span></div>
          <div class="ka">${activeReq() && activeReq().kind === "pick" ? `<button class="btn primary" id="useit">${I("check")}<span>Use it</span></button>` : ""}<button class="btn" id="openlib">${I("grid")}<span class="w">Open in Library</span></button></div></div>`;
      }
      if (r.state === "failed" || f) {
        const kept = (r.candidates || []).length && r.state === "failed";
        return `${head}<div class="failbox ${f ? f.tone : "bad"}">${I("alert")}<div><b>${E(f ? f.text : "failed")}</b></div><div class="acts" style="display:flex;gap:8px"><button class="btn" id="again">Draw again</button></div></div>${kept ? candidatesHtml(r) : ""}`;
      }
      if (r.state === "ready") {
        if (!d.keep) initKeep(r);
        return `${head}${candidatesHtml(r)}${keepFormHtml(r)}`;
      }
      return `${head}${candidatesHtml(r)}`;
    }

    function initKeep(r) {
      const sug = r.suggest || {};
      const first = (r.candidates || []).find((c) => !c.flag) || (r.candidates || [])[0];
      D().keep = { id: r.id, n: first ? first.n : 1, name: sug.name || r.english || (C.needsEnglishName(r.text || "") ? "" : r.text || ""), group: sug.group || "", keywords: JSON.parse(JSON.stringify(sug.keywords || {})), lang: "en" };
    }

    function paintDraw(v) {
      const d = D();
      if (!v.querySelector("#form")) v.innerHTML = `<div class="dbody"><div class="form" id="form"></div><div class="res" id="res" aria-live="polite"></div></div>`;
      const form = v.querySelector("#form");
      if (!form.dataset.sig || form.dataset.sig !== JSON.stringify([d.sub, d.style, d.n, d.refs, d.refOpen, drawBlocked(), S.lib && S.lib.catalog.length, S.status && [S.status.today, S.status.cap, S.status.month_images, C.drawState(S.status, nowMs())]])) {
        const keep = document.activeElement && form.contains(document.activeElement) ? document.activeElement.id : "";
        const pos = keep && document.activeElement.selectionStart;
        form.innerHTML = formHtml();
        form.dataset.sig = JSON.stringify([d.sub, d.style, d.n, d.refs, d.refOpen, drawBlocked(), S.lib && S.lib.catalog.length, S.status && [S.status.today, S.status.cap, S.status.month_images, C.drawState(S.status, nowMs())]]);
        const back = keep && form.querySelector("#" + keep);
        if (back) { back.focus(); if (pos != null && back.setSelectionRange) try { back.setSelectionRange(pos, pos); } catch (_) {} }
      }
      const res = v.querySelector("#res");
      const focused = document.activeElement && res.contains(document.activeElement) ? document.activeElement : null;
      const id = focused && focused.id; const pos = focused && focused.selectionStart;
      res.innerHTML = resultsHtml();
      if (id) { const b = res.querySelector("#" + id); if (b) { b.focus(); try { b.setSelectionRange?.(pos, pos); } catch (_) {} } }
      tickClock();
    }
    let clock = null;
    function tickClock() {
      const r = D().reqId && reqById(D().reqId);
      const working = r && (r.state === "working" || r.state === "queued");
      if (working && !clock) clock = setInterval(() => {
        const rr = reqById(D().reqId);
        const e = el.querySelector("#elapsed");
        if (e && rr) e.textContent = Math.max(0, Math.round((Date.now() - Date.parse(rr.started || rr.created)) / 1000)) + " s";
      }, 1000);
      if (!working && clock) { clearInterval(clock); clock = null; }
    }

    // ---- Requests ---------------------------------------------------------------------------
    function paintRequests(v) {
      const rows = S.requests.map((r) => ({ r, row: C.requestRow(r) }));
      const card = S.reqCard ? reqById(S.reqCard) : null;
      const head = `<div class="rhead"><span>id</span><span>kind</span><span>for</span><span class="c-from">from</span><span>state</span><span>age</span><span>waiting</span><span></span></div>`;
      const body = rows.length ? rows.map(({ r, row }) => `<button class="rrow" data-rreq="${E(r.id)}" aria-label="${E(r.id)}, ${E(row.kind)}, ${E(row.state)}">
          <span class="mono idc">${E(row.id)}</span><span class="kind">${I(row.kind === "pick" ? "grid" : row.kind === "draw" ? "pencil" : "upload")}<span class="w">${E(row.kind)}</span></span>
          <span class="forc">${E(row.for)}</span><span class="fromc">${E(row.from)}</span><span class="st stc ${row.tone}">${E(row.state)}</span><span class="agec">${E(row.age)}</span>
          <span class="waitc">${row.waiting ? '<span class="wait"><i></i>waiting</span>' : ""}</span><span class="openc"><span class="btn">Open</span></span></button>`).join("")
        : `<div class="rempty">No requests.</div>`;
      const nopen = openReqs().length;
      v.innerHTML = `<div class="rbody"><div class="sec"><b>Requests</b>${nopen ? `<span class="chip info">${nopen} open</span>` : ""}</div><div class="rtable" role="table">${head}${body}</div>${card ? `<div style="margin-top:14px">${requestCardHtml(card)}</div>` : ""}</div>`;
    }
    function requestCardHtml(r) {
      if (r.state === "awaiting-approval" && r.kind === "draw") return approvalCard(r);
      if (C.billedRestart(r)) return `<div class="askcard" data-billed="${E(r.id)}"><h3>${E(r.text || "")} <span class="chip">${E(r.style || "")}</span></h3><span class="why bad">${I("alert")}${E(C.BILLED_WORDS)} Not repeated.</span>
        <dl class="facts"><dt>request</dt><dd class="m">${E(r.id)}</dd><dt>asked by</dt><dd>${E(r.from || "")}</dd></dl><div class="acts"><button class="btn primary" data-b="redo-billed" data-bk="${E(r.id)}">${I("undo")}<span>Redo</span></button></div></div>`;
      const row = C.requestRow(r);
      return `<div class="askcard"><h3>${E(row.for)}</h3><dl class="facts"><dt>request</dt><dd class="m">${E(r.id)}</dd><dt>kind</dt><dd>${E(row.kind)}</dd><dt>from</dt><dd>${E(row.from)}</dd><dt>state</dt><dd><span class="st ${row.tone}">${E(row.state)}</span></dd><dt>age</dt><dd>${E(row.age)}</dd></dl>
        <div class="acts"><button class="btn primary" data-open-req="${E(r.id)}">Open</button></div></div>`;
    }

    // ---- Budget (design 12) -----------------------------------------------------------------
    // Everything here is drawn from `status.budget` (the worker's decision and its limits) and the
    // `stats` item (what the ledger adds up to). The page works out no level and no price.
    const nowMs = () => Date.now();
    const stats = () => { const st = S.items.stats; return (st && (st.body || st)) || {}; };
    const budget = () => (S.status && S.status.budget) || null;
    const rulesOf = () => stats().rules || {};
    const pctMarks = () => { const r = rulesOf(); return [r.warn_pct || 50, r.confirm_pct || 70]; };
    const nf = (n) => String(n == null ? "-" : n);
    const usd2 = (v) => (v == null ? "-" : C.money2(v));
    const WORD_OF = { ok: "ok", warn: "warn", confirm: "confirm", blocked: "blocked" };
    const unitOf = (key) => (/\.usd$/.test(key) ? "usd" : "images");

    /** A meter: used so far, this draw hatched, ticks at the two percents. */
    function meterHtml(l, marks) {
      const lvl = C.LEVEL_CLASS[l.level] || "ok";
      const used = Math.min(100, l.pct || 0);
      const after = Math.min(100, l.pct_after == null ? used : l.pct_after);
      const [w, c] = pctMarks();
      const ticks = marks === false || C.isSource(l.key) ? "" : `<i class="b-g" style="left:${used}%;width:${Math.max(0, after - used)}%"></i><u style="left:${w}%"></u><u style="left:${c}%"></u>`;
      return `<span class="b-meter ${lvl === "ok" ? "" : lvl}" aria-hidden="true"><i class="b-f" style="width:${used}%"></i>${ticks}</span>`;
    }
    function levelHtml(l) {
      const stop = C.isSource(l.key) && l.level === "ok";
      const cls = stop ? "off" : C.LEVEL_CLASS[l.level] || "ok";
      return `<span class="b-lv ${cls}"><i></i>${stop ? "stop only" : WORD_OF[l.level] || l.level}</span>`;
    }
    const limitIcon = (key) => I(C.isSource(key) ? "user" : C.LIMIT_ICON[key] || "gauge");

    // R1 ------------------------------------------------------------------------------------
    function r1Html() {
      const b = budget() || {};
      const sw = b.switch || {};
      const paused = sw.on === false || b.state === "off";
      const fake = b.backend === "fake";
      const ld = stats().last_draw;
      return `<section class="b-panel b-sw" id="b-r1">
        <button class="b-pw" role="switch" aria-checked="${!paused}" data-b="switchcard"><span class="b-track"></span><span><b>${paused ? "Drawing PAUSED" : "Drawing ON"}</b><small>${paused ? "blocks every source" : fake ? "Test drawings, no cost" : "Gemini, real money"}</small></span></button>
        <span class="b-last">${ld ? `Last draw ${E(C.wallClock(ld.at))} by ${E(ld.by)}` : ""}</span>
        <button class="b-ask" role="switch" aria-checked="${!!b.confirm_every_draw}" data-b="ask"><span class="b-mini"></span>Ask every time</button>
        ${paused ? `<button class="btn big" data-b="resume">${I("play")}<span class="w">Resume</span></button>` : `<button class="btn big danger" data-b="switchcard">${I("pause")}<span class="w">Pause...</span></button>`}
        <button class="btn big sq" data-b="rules" title="Rules" aria-label="Rules">${I("sliders")}</button></section>`;
    }

    // R2 ------------------------------------------------------------------------------------
    function r2Html() {
      const st = stats(), t = st.today || {}, m = st.month || {};
      const test = st.test_today ? `<div class="b-s">Test drawings: ${nf(st.test_today)} today, not counted</div>` : "";
      return `<section class="b-tiles" id="b-r2">
        <div class="b-tile"><div class="b-k">${I("clock")}Today</div><div class="b-v">${nf(t.images)}<small>images</small></div><div class="b-s"><b style="color:var(--ink)">${usd2(t.usd)}</b> · yesterday ${nf(t.yesterday_images)} images, ${usd2(t.yesterday_usd)}</div>${test}</div>
        <div class="b-tile"><div class="b-k">${I("calendar")}Month</div><div class="b-v">${nf(m.images)}<small>images</small></div><div class="b-s"><b style="color:var(--ink)">${usd2(m.usd)}</b>${m.pace_usd != null ? ` · <span class="warn" style="${m.over_cap ? "color:var(--warn);font-weight:600" : ""}">pace ${usd2(m.pace_usd)}${m.over_cap ? ", over cap" : ""}</span>` : ""}</div></div>
        <div class="b-tile"><div class="b-k">${I("check")}Kept</div><div class="b-v">${nf(m.kept)}<small>of ${nf(m.images)}</small></div><div class="b-s">${m.kept_pct != null ? `${m.kept_pct}% of drawn images` : ""}</div></div>
        <div class="b-tile"><div class="b-k">${I("dollar")}Per kept icon</div><div class="b-v">${usd2(m.per_kept_usd)}</div><div class="b-s">${m.kept ? `${usd2(m.usd)} over ${m.kept} kept` : ""}</div></div></section>`;
    }

    // R3 ------------------------------------------------------------------------------------
    function r3Html() {
      const b = budget() || {};
      const lims = b.limits || [];
      const sel = S.bsel && S.bsel.t === "limit" ? S.bsel.k : null;
      const nreq = (b.request || {}).n || (rulesOf().per_request || 4);
      const [w, c] = pctMarks();
      const rows = lims.map((l) => {
        const key = l.key;
        const f = (v) => C.fmtLimit(l, v);
        const resets = l.rolling ? `rolling ${E(l.rolling)}` : E(C.inText(l.resets));
        return `<button class="b-lg b-row" data-b="limit" data-bk="${E(key)}" aria-pressed="${sel === key}" aria-label="${E(l.label || key)}, ${f(l.used)} of ${f(l.cap)}, ${E(l.level)}">
          <span class="b-nm">${limitIcon(key)}<span>${E(l.label || key)}</span></span>
          <span class="b-r b-num b-usedcol">${f(l.used)}</span><span class="b-r b-num b-dim b-cap">${f(l.cap)}</span>
          <span class="b-meterwrap"><small class="b-nl">${E(l.label || key)}</small>${meterHtml(l)}</span>
          <span class="b-r b-num b-left">${f(l.left)}</span><span class="b-lvc">${levelHtml(l)}</span><span class="b-rs">${resets}</span>
          <span class="b-ed">${I("pencil")}</span><span class="b-pairv">${f(l.used)} / ${f(l.cap)}</span></button>`;
      }).join("");
      return `<section class="b-panel" id="b-r3"><div class="b-ph"><h3>${I("gauge")}Limits</h3><span class="b-sp"></span><button class="btn" data-b="rules">${I("sliders")}<span class="w">Rules</span></button></div>
        <div class="b-lg b-head"><span>Limit</span><span class="b-r">Used</span><span class="b-r">Cap</span><span>Used, with this draw (${nreq})</span><span class="b-r">Left</span><span>Level</span><span>Resets</span><span></span></div>${rows}
        <div class="b-legend"><span><s style="background:var(--f-ok)"></s>used</span><span><s style="background:repeating-linear-gradient(135deg,rgba(20,24,36,.4) 0 3px,#e3e8f2 3px 6px)"></s>this draw, ${nreq} images</span><span><s style="width:2px;height:12px;background:rgba(20,24,36,.55)"></s>warn ${w}% and confirm ${c}%</span></div></section>`;
    }

    // R4 chart --------------------------------------------------------------------------------
    function chartData() {
      const h = stats().history || [];
      const usd = S.unit === "usd";
      return h.map((r) => ({ day: r.day, kept: usd ? r.usd_kept : r.kept, not_kept: usd ? r.usd_not_kept : r.not_kept, failed: usd ? r.usd_failed : r.failed }));
    }
    function r4Html() {
      const h = stats().history || [];
      const range = h.length ? `${C.dayLabel(h[0].day).replace(/^\w+ /, "")} to ${C.dayLabel(h[h.length - 1].day).replace(/^\w+ /, "")}` : "";
      return `<section class="b-panel" id="b-r4"><div class="b-ph"><h3>${I("trend")}History <span class="b-sub">${E(range)}</span></h3><span class="b-sp"></span>
        <div class="b-seg" role="group" aria-label="Unit"><button aria-pressed="${S.unit === "img"}" data-b="unit" data-bk="img">${I("image")}<span class="w">Images</span></button><button aria-pressed="${S.unit === "usd"}" data-b="unit" data-bk="usd">${I("dollar")}<span class="w">Dollars</span></button></div></div>
        <div class="b-chartbox"><div class="b-readout" id="b-readout"></div><svg id="b-chart" role="img" aria-label="${S.unit === "usd" ? "Dollars" : "Images"} per day, stacked by outcome, with the day cap"></svg></div></section>`;
    }
    function drawChart() {
      const svg = el.querySelector("#b-chart");
      if (!svg) return;
      const data = chartData();
      const usd = S.unit === "usd";
      const wide = (svg.parentNode && svg.parentNode.clientWidth) || 640;
      const W = Math.max(280, wide - (el.clientWidth && el.clientWidth < 600 ? 24 : 32)), H = 250;
      const narrow = W < 460;
      const m = { l: narrow ? 34 : 42, r: narrow ? 8 : 16, t: 14, b: 26 };
      const lim = C.limitOf(budget(), usd ? "day.usd" : "day.images") || {};
      const cap = lim.cap || 0;
      const peak = Math.max(0, ...data.map((d) => d.kept + d.not_kept + d.failed));
      const step = usd ? 1 : 10;
      const ymax = Math.max(step, Math.ceil((Math.max(cap, peak) * 1.1) / step) * step);
      const pw = W - m.l - m.r, ph = H - m.t - m.b, n = Math.max(1, data.length), bw = pw / n;
      const y = (v) => m.t + ph - (v / ymax) * ph;
      let s = "";
      for (let t = 0; t <= ymax + 1e-9; t += step) s += `<line x1="${m.l}" x2="${W - m.r}" y1="${y(t)}" y2="${y(t)}" stroke="#e3e8f2"/><text x="${m.l - 6}" y="${y(t) + 4}" text-anchor="end">${usd ? "$" + t : t}</text>`;
      const hov = S.hover == null || S.hover >= data.length ? data.length - 1 : S.hover;
      data.forEach((d, i) => {
        const x = m.l + i * bw + bw * 0.18, w = bw * 0.64;
        const total = d.kept + d.not_kept + d.failed;
        let base = 0;
        const seg = (h, col) => { if (h <= 0) return; const yy = y(base + h), hh = y(base) - yy; s += `<rect x="${x}" y="${yy}" width="${w}" height="${Math.max(hh, 0)}" fill="${col}"/>`; base += h; };
        s += `<g class="b-bar" data-bi="${i}" tabindex="0" role="img" aria-label="${E(C.dayLabel(d.day))}, ${usd ? C.money2(total) : total + " images"}">`;
        seg(d.kept, "#1f9e6e"); seg(d.not_kept, "#9fb0d4"); seg(d.failed, "#d23a30");
        if (i === hov) s += `<rect x="${m.l + i * bw}" y="${m.t}" width="${bw}" height="${ph}" fill="#2347c5" opacity=".07"/>`;
        s += `<rect x="${m.l + i * bw}" y="${m.t}" width="${bw}" height="${ph}" fill="transparent"/></g>`;
        const every = narrow ? 4 : 2;
        if (i % every === 0 || i === data.length - 1) s += `<text x="${m.l + i * bw + bw / 2}" y="${H - 8}" text-anchor="middle">${Number(String(d.day).slice(8, 10))}</text>`;
      });
      if (cap) {
        if (lim.confirm_at) s += `<line x1="${m.l}" x2="${W - m.r}" y1="${y(lim.confirm_at)}" y2="${y(lim.confirm_at)}" stroke="#c2410c" stroke-dasharray="2 4"/><text x="${m.l + 4}" y="${y(lim.confirm_at) - 5}" style="fill:#a53a0c;font-weight:600">confirm ${pctMarks()[1]}%</text>`;
        s += `<line x1="${m.l}" x2="${W - m.r}" y1="${y(cap)}" y2="${y(cap)}" stroke="#141824" stroke-width="1.5" stroke-dasharray="6 4"/><text x="${m.l + 4}" y="${y(cap) - 5}" style="fill:#141824;font-weight:650">day cap ${usd ? C.money2(cap) : cap}</text>`;
      }
      svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
      svg.innerHTML = s;
      const d = data[hov];
      const ro = el.querySelector("#b-readout");
      if (d && ro) {
        const f = (v) => (usd ? C.money2(v) : v);
        ro.innerHTML = `<b>${E(C.dayLabel(d.day))}${hov === data.length - 1 ? " (so far)" : ""}</b><span class="b-key"><s style="background:#1f9e6e"></s>kept <b>${f(d.kept)}</b></span><span class="b-key"><s style="background:#9fb0d4"></s>not kept <b>${f(d.not_kept)}</b></span><span class="b-key"><s style="background:#d23a30"></s>failed <b>${f(d.failed)}</b></span><span class="b-dim">total <b style="color:var(--ink)">${f(d.kept + d.not_kept + d.failed)}</b></span>`;
      }
    }

    // R5 --------------------------------------------------------------------------------------
    function r5Html() {
      const st = stats(), o = st.outcomes || {};
      const total = (o.kept || 0) + (o.not_kept || 0) + (o.failed || 0) || 1;
      const seg = (n, col) => `<i style="width:${((n || 0) / total) * 100}%;background:${col}"></i>`;
      return `<section class="b-panel" id="b-r5"><div class="b-ph"><h3>${I("check")}Created and kept <span class="b-sub">${E(st.month_name || "")}</span></h3></div>
        <div class="b-fun"><div class="b-stack" role="img" aria-label="${nf(o.kept)} kept, ${nf(o.not_kept)} not kept, ${nf(o.failed)} failed">${seg(o.kept, "var(--f-ok)")}${seg(o.not_kept, "#9fb0d4")}${seg(o.failed, "var(--f-bad)")}</div>
        <dl class="b-facts"><dt>Asked</dt><dd>${nf(o.asked)} requests</dd><dt>Drawn</dt><dd>${nf(o.drawn)} images</dd>
        <dt><s style="background:var(--f-ok)"></s>Kept</dt><dd>${nf(o.kept)}</dd><dt><s style="background:#9fb0d4"></s>Not kept</dt><dd>${nf(o.not_kept)} · ${usd2(o.not_kept_usd)}</dd>
        <dt><s style="background:var(--f-bad)"></s>Failed or blocked</dt><dd>${nf(o.failed)} requests</dd><dd class="b-sep"></dd><dd class="b-sep"></dd>
        <dt>Retries and naming</dt><dd>${usd2(o.retries_usd)}</dd><dt>Test drawings</dt><dd>${nf(o.test || 0)} this month</dd></dl></div></section>`;
    }

    // R6 --------------------------------------------------------------------------------------
    function r6Html() {
      const st = stats(), src = st.sources || [], tot = st.totals || {};
      const share = (s) => (tot.images ? Math.round((s.images / tot.images) * 100) : 0);
      const rows = src.map((s, i) => `<button class="b-sg b-row" data-b="src" data-bi="${i}" aria-label="${E(s.source)}, ${nf(s.images)} images, ${usd2(s.usd)}"><span class="b-srcn">${E(s.source)}</span><span class="b-hide b-dim">${E(s.app || "")}</span><span class="b-r b-num">${nf(s.images)}</span><span class="b-r b-num">${usd2(s.usd)}</span><span class="b-r b-num b-hide">${nf(s.kept)}</span><span class="b-r b-num b-hide">${s.per_kept_usd == null ? "-" : usd2(s.per_kept_usd)}</span><span class="b-r b-num b-hide">${nf(s.refused)}</span><span class="b-hide b-share" title="${share(s)}% of images"><i style="width:${share(s)}%"></i></span><span class="b-chev">${I("chevron")}</span></button>`).join("");
      return `<section class="b-panel" id="b-r6"><div class="b-ph"><h3>${I("user")}By source <span class="b-sub">${E(st.month_name || "")}</span></h3></div>
        <div class="b-sg b-head"><span>Source</span><span class="b-hide">App</span><span class="b-r">Images</span><span class="b-r">Dollars</span><span class="b-r b-hide">Kept</span><span class="b-r b-hide">Per kept</span><span class="b-r b-hide">Refused</span><span class="b-hide">Share</span><span class="b-chev"></span></div>${rows}
        ${st.retries_usd != null ? `<div class="b-sg"><span class="b-dim">Retries, naming</span><span class="b-hide"></span><span class="b-r b-num"></span><span class="b-r b-num">${usd2(st.retries_usd)}</span><span class="b-hide"></span><span class="b-hide"></span><span class="b-hide"></span><span class="b-hide"></span><span class="b-chev"></span></div>` : ""}
        <div class="b-sg b-foot"><span>Total</span><span class="b-hide"></span><span class="b-r b-num">${nf(tot.images)}</span><span class="b-r b-num">${usd2(tot.usd)}</span><span class="b-r b-num b-hide">${nf(tot.kept)}</span><span class="b-r b-num b-hide">${tot.per_kept_usd == null ? "-" : usd2(tot.per_kept_usd)}</span><span class="b-r b-num b-hide">${nf(tot.refused)}</span><span class="b-hide"></span><span class="b-chev"></span></div></section>`;
    }

    // R7 --------------------------------------------------------------------------------------
    const OC = { kept: ["kept", "check", "kept"], "not-kept": ["nk", "minus", "not kept"], failed: ["fail", "x", "failed"] };
    function r7Html() {
      const rec = stats().recent || [];
      const today = stats().today_date || "";
      const rows = rec.map((d, i) => {
        const oc = OC[d.outcome] || OC["not-kept"];
        const th = d.thumb ? `<img src="${E(imgUrl(d.thumb))}" alt="">` : `<span class="b-th">${I("x")}</span>`;
        return `<button class="b-dg b-row" data-b="draw" data-bi="${i}" aria-label="${E(d.subject)}, ${E(oc[2])}">${th}<span class="b-hide b-dim b-num">${E(C.whenText(d.at, today))}</span><span class="b-subj">${E(d.subject)}</span><span class="b-hide b-srcn">${E(d.source)}</span><span class="b-hide b-r b-num">${nf(d.n)}</span><span class="b-hide b-r b-num">${usd2(d.usd)}</span><span class="b-oc b-${oc[0]}">${I(oc[1])}<span class="w">${oc[2]}</span></span><span class="b-chev">${I("chevron")}</span></button>`;
      }).join("");
      return `<section class="b-panel" id="b-r7"><div class="b-ph"><h3>${I("clock")}Recent draws</h3></div>
        <div class="b-dg b-head"><span></span><span>Time</span><span>Subject</span><span>Source</span><span class="b-r">Images</span><span class="b-r">Dollars</span><span>Outcome</span></div>${rows || `<div class="b-ph b-dim">No draws yet.</div>`}</section>`;
    }

    // R8, R9 ----------------------------------------------------------------------------------
    const LOG_ICON = { cross: "bell", change: "sliders", pause: "pause", resume: "play", refuse: "x", push: "bell", keep: "check", trueup: "shield", repair: "shield", other: "list" };
    function r8Html() {
      const log = stats().log || [];
      const today = stats().today_date || "";
      const rows = log.map((x) => `<div class="b-lgr ${x.tone === "bad" ? "bad" : x.tone === "warn" ? "warn" : ""}"><span class="b-hide b-dim b-num">${E(C.whenText(x.at, today))}</span>${I(LOG_ICON[x.kind] || "list")}<span class="b-tx" title="${E(x.text)}">${E(x.text)}</span><span class="b-hide b-srcn">${E(x.by || "")}</span></div>`).join("");
      return `<section class="b-panel" id="b-r8"><div class="b-ph"><h3>${I("list")}Log</h3></div>${rows || `<div class="b-ph b-dim">Nothing yet.</div>`}</section>`;
    }
    function r9Html() {
      const g = (budget() || {}).google || {};
      const lm = stats().last_month || null;
      const body = g.isolated
        ? `<dl class="b-cf" style="margin:0"><dt>Project</dt><dd>Own project ${E(g.project || "")}</dd><dt>Quota verified</dt><dd>${E(g.quota_verified_at || "not yet")}</dd>${g.last_trueup ? `<dt>Last reconciliation</dt><dd>${E(g.last_trueup.month)}: drift ${nf(g.last_trueup.drift_pct)}%</dd>` : ""}</dl>`
        : `<div class="b-gbox">${I("alert")}No Google backstop yet</div><dl class="b-cf" style="margin:0"><dt>Project</dt><dd>shared with Mealy</dd><dt>Ceilings</dt><dd>held at the defaults</dd>${lm ? `<dt>${E(lm.name)} ledger</dt><dd>${usd2(lm.usd)}, list price</dd>` : ""}</dl>`;
      return `<section class="b-panel" id="b-r9"><div class="b-ph"><h3>${I("shield")}Google backstop</h3></div><div class="b-gbody">${body}<p class="b-gnote">${E(C.googleFooter(g))}</p></div></section>`;
    }

    // cards -----------------------------------------------------------------------------------
    const closeBtn = `<button class="b-sheetclose" data-b="close" aria-label="Close">${I("x")}</button>`;
    function stepperHtml(key, label, st, fmt) {
      return `<div class="b-stp" data-step="${E(key)}"><button data-b="lower" data-bk="${E(key)}" aria-label="Lower ${E(label)}" ${st.canLower ? "" : "disabled"}>${I("minus")}</button><div class="b-val" aria-live="polite">${E(st.shown)}</div><button data-b="raise" data-bk="${E(key)}" aria-label="Raise ${E(label)}" ${st.canRaise ? "" : "disabled"} ${st.locked ? 'title="Raising is locked until Icons has its own Google project"' : ""}>${I("plus")}</button></div>`;
    }
    function limitCardHtml(key) {
      const b = budget() || {};
      const l = C.limitOf(b, key);
      if (!l) return `${closeBtn}<h2>No such limit</h2>`;
      const g = b.google || {};
      const st = C.stepperOf(l, S.drafts[key], g);
      const f = (v) => C.fmtLimit(l, v);
      const hist = (stats().limit_history || {})[key];
      const histHtml = hist ? `<span class="b-lab">${E(hist.title)}</span><div class="b-hist">${hist.rows.map((r) => {
        const p = r.cap ? Math.min(100, Math.floor((r.used / r.cap) * 100)) : 0;
        const [w, c] = pctMarks();
        return `<div class="b-hr"><span class="b-dim">${E(r.label)}</span><span class="b-r">${l.unit === "usd" ? C.money2(r.used) : r.used}</span><span class="b-meter ${p >= c ? "conf" : p >= w ? "warn" : ""}"><i class="b-f" style="width:${p}%"></i></span></div>`;
      }).join("")}</div>` : "";
      const day = /^day\./.test(key);
      const ask = S.raiseAsk === key;
      const ex = C.extendFor(l);
      const exText = l.unit === "usd" ? `${C.money2(ex.usd)}` : `${ex.images} images`;
      return `${closeBtn}<h2>${limitIcon(key)}${E(l.label || key)}</h2>
        <div class="b-lead"><b>${f(l.used)}</b><span>of ${f(l.cap)}</span><span style="margin-left:auto">${levelHtml(l)}</span></div>${meterHtml(l)}
        <dl class="b-cf"><dt>Resets</dt><dd>${l.rolling ? `rolling ${E(l.rolling)}` : E(C.inText(l.resets))}</dd><dt>With this draw</dt><dd>${f(l.after)} (${nf(l.pct_after)}%)</dd><dt>Ceiling</dt><dd>${f(st.ceiling)}${st.locked ? `, held at ${f(st.held)}` : ""}</dd></dl>
        <span class="b-lab">Cap</span>${stepperHtml(key, l.label || key, st)}
        ${st.locked ? `<div class="b-hint warn">${I("lock")}<span>Raising is locked: no Google backstop yet. Lowering saves at once.</span></div>` : `<div class="b-hint">${I("alert")}<span>Lowering saves at once. Raising needs Save.</span></div>`}
        <div class="b-acts">${day ? `<button class="btn" data-b="extend" data-bk="${E(key)}" ${C.canExtend(l, g) ? "" : "disabled"}>${I("plus")}Raise today</button>` : ""}<button class="btn primary" data-b="save" data-bk="${E(key)}" ${st.raising ? "" : "disabled"}>${I("check")}Save</button></div>
        ${ask ? `<div class="b-callout">${I("alert")}<span>Raise ${E(l.label)} by ${E(exText)} until midnight?</span></div><div class="b-acts"><button class="btn" data-b="extend-no">Cancel</button><button class="btn primary" data-b="extend-yes" data-bk="${E(key)}">${I("check")}Confirm</button></div>` : ""}
        ${histHtml}`;
    }
    function untilSeg() {
      return `<div class="b-seg b-untils" role="group" aria-label="Until">${C.UNTILS.map((u) => `<button aria-pressed="${S.until === u[0]}" data-b="until" data-bk="${E(u[0])}">${u[1]}</button>`).join("")}</div>`;
    }
    function switchCardHtml() {
      const b = budget() || {};
      const sw = b.switch || {};
      const paused = sw.on === false || b.state === "off";
      if (paused) return `${closeBtn}<h2>${I("power")}Drawing is paused</h2>
        <dl class="b-cf"><dt>Reason</dt><dd>${E(sw.reason || "")}</dd><dt>By</dt><dd>${E(sw.by || "")}</dd><dt>Until</dt><dd>${sw.until ? E(C.wallText(sw.until)) : "you resume"}</dd><dt>Blocks</dt><dd>every source, tests too</dd></dl>
        <div class="b-acts"><button class="btn primary big" data-b="resume">${I("play")}Resume</button></div>`;
      return `${closeBtn}<h2>${I("power")}Pause drawing</h2>
        <span class="b-lab">Reason</span><input class="in" id="b-reason" value="${E(S.reason)}" aria-label="Reason" placeholder="too many tests">
        <span class="b-lab">Until</span>${untilSeg()}
        <div class="b-callout">${I("alert")}<span>A draw already running finishes. Queued ones fail with nothing spent.</span></div>
        <div class="b-acts"><button class="btn danger big" data-b="pause">${I("pause")}Pause</button></div>
        <div class="b-togrow"><span><b>Ask every time</b><br><span class="b-dim" style="font-size:12.5px">every real draw needs a yes</span></span><button class="b-ask" role="switch" aria-checked="${!!b.confirm_every_draw}" data-b="ask"><span class="b-mini"></span>${b.confirm_every_draw ? "On" : "Off"}</button></div>
        <span class="b-lab">Who may resume</span><span class="b-dim" style="font-size:13px">The page or a terminal. A session may only pause.</span>`;
    }
    function ruleRow(label, key, cur, min, max, suf) {
      const v = S.drafts[key] == null ? cur : S.drafts[key];
      return `<div class="b-togrow" style="margin-top:0"><span>${label}</span><span class="b-stp" style="grid-template-columns:40px 64px 40px;width:auto"><button data-b="rlower" data-bk="${key}" aria-label="Lower ${label}" style="height:40px" ${v <= min ? "disabled" : ""}>${I("minus")}</button><span class="b-val" style="height:40px;font-size:16px">${v}${suf}</span><button data-b="rraise" data-bk="${key}" aria-label="Raise ${label}" style="height:40px" ${v >= max ? "disabled" : ""}>${I("plus")}</button></span></div>`;
    }
    function rulesCardHtml() {
      const r = rulesOf();
      const warn = S.drafts.warn == null ? r.warn_pct : S.drafts.warn;
      const conf = S.drafts.confirm == null ? r.confirm_pct : S.drafts.confirm;
      const dirty = ["warn", "confirm", "per-request"].some((k) => S.drafts[k] != null);
      const ok = C.percentsValid(warn, conf);
      const prices = (r.prices || []).map((p) => `<div class="b-pr"><span class="mono">${E(p.model)}</span><span class="mono">${E(p.size)}</span><span class="b-r">$${Number(p.usd).toFixed(3)}</span><span class="b-r">${p.measured == null ? "-" : "$" + Number(p.measured).toFixed(3)}</span></div>`).join("");
      return `${closeBtn}<h2>${I("sliders")}Rules</h2>
        ${ruleRow("Warn at", "warn", r.warn_pct, 1, (S.drafts.confirm == null ? r.confirm_pct : S.drafts.confirm) - 1, "%")}${ruleRow("Confirm at", "confirm", r.confirm_pct, (S.drafts.warn == null ? r.warn_pct : S.drafts.warn) + 1, 100, "%")}${ruleRow("Per request", "per-request", r.per_request, 1, 4, " img")}
        <div class="b-togrow"><span>Push notifications</span><button class="b-ask" role="switch" aria-checked="${!!r.notify}" data-b="notify"><span class="b-mini"></span>${r.notify ? "On" : "Off"}</button></div>
        <div class="b-hint ${ok ? "" : "warn"}">${I("alert")}<span>Needs 1 ≤ warn < confirm ≤ 100.</span></div>
        <div class="b-acts"><button class="btn primary" data-b="rsave" ${dirty && ok ? "" : "disabled"}>${I("check")}Save</button></div>
        <span class="b-lab">Prices, list price per image</span>
        <div class="b-pr b-head"><span>Model</span><span>Size</span><span class="b-r">Set</span><span class="b-r">Measured</span></div>${prices}
        ${r.measured_note ? `<div class="b-hint" style="margin-top:10px">${I("check")}<span>${E(r.measured_note)}</span></div>` : ""}`;
    }
    function drawCardHtml(i) {
      const d = (stats().recent || [])[i];
      if (!d) return `${closeBtn}<h2>No such draw</h2>`;
      const oc = OC[d.outcome] || OC["not-kept"];
      const cands = Array.from({ length: d.n || 0 }, (_, j) => `<div>${d.thumb ? `<img src="${E(imgUrl(d.thumb))}" alt="">` : I("x")}${d.outcome === "kept" && j + 1 === d.kept_n ? `<span class="b-tk">${I("check")}</span>` : ""}</div>`).join("");
      return `${closeBtn}<h2 class="m">${E(d.id)}</h2><div class="b-lead"><b style="font-size:22px">${E(d.subject)}</b></div><div class="b-cands">${cands}</div>
        <dl class="b-cf"><dt>When</dt><dd>${E(C.whenText(d.at, stats().today_date || ""))}</dd><dt>Source</dt><dd class="m">${E(d.source)}</dd><dt>Style</dt><dd>${E(d.style || "")}</dd><dt>Outcome</dt><dd><span class="b-oc b-${oc[0]}">${d.outcome === "kept" ? `kept ${d.kept_n ? d.kept_n + " of " + d.n : ""}` : d.outcome === "failed" ? "failed, nothing billed" : "not kept"}</span></dd>
        <dt>Cost</dt><dd>${usd2(d.usd)}</dd><dt>Draw</dt><dd>${usd2(d.usd_draw)}</dd><dt>Retries</dt><dd>${usd2(d.usd_retries)}</dd><dt>Naming</dt><dd>${usd2(d.usd_naming)}</dd><dt>Level at admit</dt><dd>${E(d.level || "")}${d.month_pct != null ? `, month ${d.month_pct}%` : ""}</dd></dl>`;
    }
    function srcCardHtml(i) {
      const s = (stats().sources || [])[i];
      if (!s) return `${closeBtn}<h2>No such source</h2>`;
      const l = C.limitOf(budget(), "source:" + s.source);
      const g = (budget() || {}).google || {};
      const own = l ? `<span class="b-lab">Cap a day</span>${stepperHtml(l.key, "the source cap", C.stepperOf(l, S.drafts[l.key], g))}<div class="b-acts"><button class="btn primary" data-b="save" data-bk="${E(l.key)}" ${C.stepperOf(l, S.drafts[l.key], g).raising ? "" : "disabled"}>${I("check")}Save</button></div>`
        : `<div class="b-hint" style="margin-top:14px">${I("check")}<span>No per-source cap. The day and month caps apply.</span></div>`;
      return `${closeBtn}<h2>${I("user")}${E(s.source)}</h2><dl class="b-cf"><dt>App</dt><dd>${E(s.app || "")}</dd><dt>Images</dt><dd>${nf(s.images)}</dd><dt>Dollars</dt><dd>${usd2(s.usd)}</dd><dt>Kept</dt><dd>${nf(s.kept)}</dd><dt>Per kept</dt><dd>${s.per_kept_usd == null ? "-" : usd2(s.per_kept_usd)}</dd><dt>Refused</dt><dd>${nf(s.refused)}</dd><dt>Today</dt><dd>${nf(s.today)} images</dd><dt>Own cap</dt><dd>${l ? `${l.cap} a day` : "none"}</dd></dl>${own}`;
    }
    function bcardHtml() {
      const t = S.bsel || {};
      if (t.t === "switch") return switchCardHtml();
      if (t.t === "rules") return rulesCardHtml();
      if (t.t === "draw") return drawCardHtml(t.i);
      if (t.t === "src") return srcCardHtml(t.i);
      if (t.t === "limit") return limitCardHtml(t.k);
      return "";
    }

    function paintBudget(v) {
      if (!budget() && !S.items.stats) {
        v.innerHTML = `<div class="b-view"><div class="rempty">No budget yet. The worker writes it when it runs.</div></div>`;
        return;
      }
      if (!S.bsel) { const lims = (budget() || {}).limits || []; S.bsel = { t: "limit", k: (lims.find((l) => l.key === "month.usd") || lims[0] || {}).key }; }
      const focus = document.activeElement && document.activeElement.id && v.contains(document.activeElement) ? document.activeElement : null;
      const fid = focus && focus.id; const pos = focus && focus.selectionStart;
      v.innerHTML = `<div class="b-view"><div class="b-body"><main class="b-main">${r1Html()}${r2Html()}${r3Html()}<div class="b-two">${r4Html()}${r5Html()}</div>${r6Html()}${r7Html()}<div class="b-pair">${r8Html()}${r9Html()}</div></main>
        <aside class="b-card" id="b-card" aria-live="polite">${bcardHtml()}</aside></div><div class="b-scrim" id="b-scrim" data-b="close"></div></div>`;
      drawChart();
      if (fid) { const n = v.querySelector("#" + fid); if (n) { n.focus(); try { n.setSelectionRange(pos, pos); } catch (_) {} } }
    }

    // writes ----------------------------------------------------------------------------------
    S.drafts = {}; S.until = "none"; S.reason = ""; S.unit = "img"; S.hover = null; S.bsel = null; S.bsheet = false; S.raiseAsk = null; S.dlg = null;
    const pendingOps = {};
    let refreshedFor = "";
    /** One budget action: an `ans-<id>` item for the worker's control thread (plan 3.1). */
    async function budgetDo(op, args, done) {
      const item = C.budgetItem(op, args, nowMs());
      const ok = await put("ans-" + item.id, item.body);
      if (ok) { pendingOps[item.id] = op; if (done) toast(done); }
      return ok;
    }
    /** The worker's answers: a failed one says why; a finished one drops the drafts it was about. */
    function checkReplies() {
      for (const id of Object.keys(pendingOps)) {
        const r = C.budgetReply(S.items, id);
        if (!r) continue;
        delete pendingOps[id];
        S.drafts = {};
        if (r.state === "failed") toast(r.error || r.code || "The worker refused it.");
      }
    }
    /** A status past `valid_until` is unknown: file one `refresh` per value, the worker rewrites it (R14). */
    let staleTimer = null;
    function checkStale() {
      const b = S.status && S.status.budget;
      clearTimeout(staleTimer);
      if (!b || !b.valid_until) return;
      if (!C.budgetStale(b, nowMs())) {
        const wait = Date.parse(b.valid_until) - nowMs();
        if (wait > 0 && wait < 2147483647) staleTimer = setTimeout(() => { derive(); paintAll(); }, wait + 250);
        return;
      }
      if (refreshedFor !== b.valid_until) { refreshedFor = b.valid_until; budgetDo("refresh", {}); }
    }
    function openBCard(sel) { S.bsel = sel; S.bsheet = true; S.raiseAsk = null; paintAll(); }
    function openBudgetLimit(key) { S.tab = "budget"; openBCard({ t: "limit", k: key }); }

    // the confirm dialog ----------------------------------------------------------------------
    function dlgHtml() {
      const d = S.dlg;
      if (!d) return "";
      const m = d.model;
      const meter = m.meter ? `<div><div class="b-lh"><span>${E(m.limit)}</span><span class="b-num">${E(`${m.fromText} → ${m.afterText}${m.capText ? ` of ${m.capText}` : ""}`)}</span></div>
        <span class="b-meter ${m.kind === "ask" ? "" : "conf"}" style="margin:10px 0 4px"><i class="b-f" style="width:${Math.min(100, m.meter.used || 0)}%;${m.kind === "ask" ? "background:var(--accent)" : ""}"></i><i class="b-g" style="left:${Math.min(100, m.meter.used || 0)}%;width:${Math.max(0, Math.min(100, m.meter.after || 0) - (m.meter.used || 0))}%"></i></span></div>` : "";
      return `<div class="b-modal" id="b-modal"><div class="b-dlg" role="dialog" aria-modal="true" aria-labelledby="b-dt"><div class="b-hd"><span class="b-ic ${m.tone === "info" ? "info" : ""}">${I(m.kind === "burst" ? "zap" : m.kind === "ask" ? "bell" : "alert")}</span><div><h2 id="b-dt">${E(m.title)}</h2><div class="b-sub">${E(m.sub)}</div></div></div>
        ${meter}<dl class="b-cf" style="margin:0">${m.rows.map((r) => `<dt>${E(r[0])}</dt><dd>${E(r[1])}</dd>`).join("")}</dl>
        <div class="b-btns"><button class="btn" data-b="dlg-cancel">Cancel</button><button class="btn ${m.kind === "ask" ? "primary" : "conf"}" id="b-yes" data-b="dlg-yes">${I("check")}${E(m.cta)}</button></div><div class="b-note">${E(m.note)}</div></div></div>`;
    }
    function paintDialog() {
      let host = el.querySelector("#dlg");
      if (!host) { host = document.createElement("div"); host.id = "dlg"; el.appendChild(host); }
      const sig = S.dlg ? JSON.stringify(S.dlg.model) : "";
      if (host.dataset.sig === sig) return;
      host.dataset.sig = sig;
      host.innerHTML = dlgHtml();
      const y = host.querySelector("#b-yes");
      if (y && y.focus) y.focus();
    }
    /** The press of a Draw button: at confirm level the dialog asks first; otherwise the draw goes. */
    function askConfirmThen(kind, payload) {
      const b = C.budgetOf(S.status, nowMs());
      if (b && b.state === "confirm") { S.dlg = { kind, payload, model: C.confirmModel(b, payload.n) }; paintAll(); return true; }
      return false;
    }

    // ---- toast ------------------------------------------------------------------------------
    let toastTimer = null;
    function toast(text, action) {
      S.toast = { text, action };
      paintToast();
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => { S.toast = null; paintToast(); }, 6000);
    }
    function paintToast() {
      const t = S.toast;
      $("toast").innerHTML = t ? `<div class="toast" role="status"><span>${E(t.text)}</span>${t.action ? `<button data-toast="${E(t.action.id)}">${E(t.action.label)}</button>` : ""}</div>` : "";
    }

    // ---- actions ----------------------------------------------------------------------------
    function openDrawWith(text) {
      const d = D();
      d.sub = "words"; d.reqId = null; d.keep = null; d.subject = text || d.subject; d.english = "";
      S.tab = "draw"; paintAll();
      const s = el.querySelector("#subject"); if (s) s.focus();
    }
    async function useRef(ref) {
      const req = activeReq();
      if (!req) return;
      const picks = picksFor(req);
      const slots = C.slotsOf(req, picks);
      const target = (S.slotKey && slots.find((s) => s.key === S.slotKey)) || slots.find((s) => !s.ref) || slots[0];
      picks[target.key] = ref;
      const next = slots.find((s) => !picks[s.key]);
      S.slotKey = next ? next.key : target.key;
      S.shortlist = !!(next && req.asks && req.asks.length);
      if (next && req.asks && req.asks.length) S.q = next.key;
      S.sheet = false;
      paintAll();
    }
    async function copyText(text) {
      try { await navigator.clipboard.writeText(text); toast("Copied " + text); } catch (_) { toast(text); }
    }
    // A request opened on the Draw tab fills the form with what it asked, unless the form already holds words.
    function fillForm(r) {
      const d = D();
      if (r.kind !== "draw" || d.subject.trim()) return;
      d.subject = r.text || ""; d.english = r.english || ""; d.style = r.style || d.style; d.n = r.n || d.n;
    }
    function setRoute(r) {
      route0 = r;
      S.tab = r.tab;
      if (r.tab === "draw" && r.request) { D().reqId = r.request.id; D().keep = null; fillForm(r.request); }
      if (r.tab === "library" && r.request) {
        const slots = C.slotsOf(r.request, picksFor(r.request));
        const first = slots.find((s) => !s.ref) || slots[0];
        if (r.request.asks && r.request.asks.length && first) { S.slotKey = first.key; S.q = first.key; S.shortlist = true; }
      }
      const m = /[#&]ref=([^&]+)/.exec(location.hash || "");
      if (m) S.selected = decodeURIComponent(m[1]);
    }


    // ---- Budget clicks ----------------------------------------------------------------------
    const RULE_KEY = { warn: "warn_pct", confirm: "confirm_pct", "per-request": "per_request" };
    async function fileDraw(model) {
      const dr = D();
      const id = "r-" + hex4();
      const needEn = C.needsEnglishName(dr.subject);
      const form = { subject: dr.subject, style: dr.style, n: dr.n, refs: dr.refs, english: needEn ? dr.english : "" };
      const body = model ? C.confirmedDrawRequest(form, id, model, nowMs()) : C.drawRequest(form, id);
      if (await put("req-" + id, body)) { dr.reqId = id; dr.keep = null; paintAll(); }
    }
    async function budgetClick(t) {
      const d = t.dataset; const key = d.bk; const b = budget() || {};
      switch (d.b) {
        case "limit": return openBCard({ t: "limit", k: key });
        case "src": return openBCard({ t: "src", i: +d.bi });
        case "draw": return openBCard({ t: "draw", i: +d.bi });
        case "switchcard": S.tab = "budget"; return openBCard({ t: "switch" });
        case "rules": return openBCard({ t: "rules" });
        case "close": S.bsheet = false; return paintAll();
        case "unit": S.unit = key; return paintAll();
        case "until": S.until = key; return paintAll();
        case "pause": {
          const f = el.querySelector("#b-reason");
          const reason = ((f && f.value) || S.reason || "").trim() || "paused";
          S.reason = ""; S.bsheet = false;
          await budgetDo("pause", { reason, until: S.until }, "Pause requested");
          return paintAll();
        }
        case "resume": await budgetDo("resume", {}, "Resume asked"); return paintAll();
        case "ask": { const on = !b.confirm_every_draw; await budgetDo("ask-every-time", { on, until: on ? S.until : "none" }, on ? "Ask every time is on" : "Ask every time is off"); return paintAll(); }
        case "askoff": await budgetDo("ask-every-time", { on: false, until: "none" }, "Ask every time is off"); return paintAll();
        case "lower": case "raise": {
          const l = C.limitOf(b, key); if (!l) return;
          const st = C.stepperOf(l, S.drafts[key], b.google);
          const val = d.b === "lower" ? st.lower : st.raise;
          S.drafts[key] = val;
          if (d.b === "lower" && val < l.cap) await budgetDo("set", { key: C.setKey(key), value: val }, "Lowered");
          return paintAll();
        }
        case "save": {
          const l = C.limitOf(b, key); const v = S.drafts[key];
          if (!l || v == null || v <= l.cap) return;
          await budgetDo("set", { key: C.setKey(key), value: v }, "Saved");
          return paintAll();
        }
        case "extend": S.raiseAsk = key; return paintAll();
        case "extend-no": S.raiseAsk = null; return paintAll();
        case "extend-yes": {
          const l = C.limitOf(b, key); S.raiseAsk = null;
          if (l) await budgetDo("extend", C.extendFor(l), "Raised for today");
          return paintAll();
        }
        case "rlower": case "rraise": {
          const r = rulesOf(); const cur = S.drafts[key] == null ? r[RULE_KEY[key]] : S.drafts[key];
          const val = d.b === "rlower" ? cur - 1 : cur + 1;
          S.drafts[key] = val;
          if (d.b === "rlower" && val < r[RULE_KEY[key]] && C.percentsValid(key === "warn" ? val : S.drafts.warn == null ? r.warn_pct : S.drafts.warn, key === "confirm" ? val : S.drafts.confirm == null ? r.confirm_pct : S.drafts.confirm) || (d.b === "rlower" && key === "per-request" && val < r.per_request)) {
            await budgetDo("set", { key, value: val }, "Lowered");
          }
          return paintAll();
        }
        case "rsave": {
          const r = rulesOf();
          const warn = S.drafts.warn == null ? r.warn_pct : S.drafts.warn, conf = S.drafts.confirm == null ? r.confirm_pct : S.drafts.confirm;
          if (!C.percentsValid(warn, conf)) return;
          for (const k of ["warn", "confirm", "per-request"]) if (S.drafts[k] != null && S.drafts[k] > r[RULE_KEY[k]]) await budgetDo("set", { key: k, value: S.drafts[k] }, "Saved");
          return paintAll();
        }
        case "notify": await budgetDo("set", { key: "notify", value: rulesOf().notify ? "off" : "on" }); return paintAll();
        case "raise-limit": return openBudgetLimit(key);
        case "banner-draw": { const dr = D(); if (askConfirmThen("draw", { n: dr.n })) return; return fileDraw(null); }
        case "dlg-cancel": S.dlg = null; return paintAll();
        case "dlg-yes": { const dlg = S.dlg; S.dlg = null; paintAll(); if (dlg && dlg.kind === "draw") await fileDraw(dlg.model); return; }
        case "req-confirm": await budgetDo("confirm", { request: key }, "Confirmed"); return paintAll();
        case "req-cancel": await budgetDo("cancel", { request: key }, "Cancelled"); return paintAll();
        case "redo-billed": { await put("ans-" + key, C.redoAnswer("")); S.reqCard = null; return paintAll(); }
        default: return;
      }
    }

    el.addEventListener("click", async (ev) => {
      const bt = ev.target.closest("[data-b]");
      if (bt) { if (!bt.disabled) await budgetClick(bt); return; }
      const t = ev.target.closest("button, a, label, [data-ref], .rrow");
      if (!t) return;
      const d = t.dataset;
      if (d.tab) { S.tab = d.tab; S.sheet = false; if (d.tab !== "requests") S.reqCard = null; return paintAll(); }
      if (d.act === "push") { await put("ans-p" + hex4(), { action: "push" }); return toast("Push asked"); }
      if (d.act === "reload") return location.reload();
      if (d.act === "approvals") { S.tab = "requests"; return paintAll(); }
      if (d.act === "copy") return copyText(d.text);
      // library
      if (d.fam !== undefined && t.classList.contains("fam")) { S.family = d.fam; S.shown = PAGE; return paintAll(); }
      if (d.size) { S.size = +d.size; return paintAll(); }
      if (t.id === "qclear") { S.q = ""; S.shortlist = false; S.shown = PAGE; paintAll(); return el.querySelector("#q").focus(); }
      if (t.id === "fbtn") { S.filterOpen = !S.filterOpen; return paintAll(); }
      if (t.id === "pill") { S.reqOpen = true; return paintAll(); }
      if (t.id === "more") { S.shown += PAGE; return paintAll(); }
      if (d.slot !== undefined) { S.slotKey = d.slot; S.q = d.slot; S.shortlist = true; S.shown = PAGE; S.selected = null; S.sheet = false; paintAll(); return; }
      if (d.draw !== undefined && !d.slot) { ev.stopPropagation(); return openDrawWith(d.draw); }
      if (d.ref) { S.selected = d.ref; S.similar = null; S.sheet = true; S.retire = null; paintAll(); return; }
      if (t.id === "sheetclose") { S.sheet = false; S.selected = null; return paintAll(); }
      if (d.klang) { S.cardLang = d.klang; return paintAll(); }
      if (t.id === "skip") { const r = activeReq(); if (r) { await put("ans-" + r.id, { action: "pick", picks: {}, skipped: true }); toast("Skipped"); } return; }
      if (t.id === "usepicks") {
        const r = activeReq(); if (!r) return;
        const body = C.pickAnswer(r, picksFor(r));
        if (await put("ans-" + r.id, body)) { S.reqOpen = true; paintAll(); }
        return;
      }
      if (d.act === "use") return useRef(S.selected);
      if (d.act === "copyref") {
        await copyText(S.selected);
        if (!activeReq()) await put("selection", C.selectionItem(S.selected));
        return;
      }
      if (d.act === "variants") { const e = entryFor(S.selected); const dr = D(); dr.refs = [S.selected]; dr.style = e && e.style === "clay" ? "clay" : "glossy"; return openDrawWith(e ? e.name : ""); }
      if (d.act === "close") {
        S.similar = { of: S.selected, list: C.similarPictures(S.lib.index, S.selected, 12).filter((p) => !p.retired) };
        S.sheet = false; return paintAll();
      }
      if (d.act === "retire") {
        const e = entryFor(S.selected);
        const used = (S.lib.uses || {})[e.ref] || [];
        if (used.length) { S.retire = { ref: e.ref }; return paintAll(); }
        e.retired = true;
        await put("ans-r" + hex4(), C.retireAnswer(e.ref));
        toast(`Retired ${e.ref}.`, { id: "restore:" + e.ref, label: "Restore" });
        return paintAll();
      }
      if (d.act === "retire-cancel") { S.retire = null; return paintAll(); }
      if (d.act === "retire-replace") {
        const e = entryFor(S.selected);
        const to = el.querySelector("#repl").value;
        e.retired = true; S.retire = null;
        await put("ans-r" + hex4(), C.retireAnswer(e.ref, to));
        toast(`Retired ${e.ref}, replaced by ${to}.`, { id: "restore:" + e.ref, label: "Restore" });
        return paintAll();
      }
      if (d.act === "restore") { const e = entryFor(S.selected); e.retired = false; await put("ans-r" + hex4(), C.restoreAnswer(e.ref)); toast(`Restored ${e.ref}.`); return paintAll(); }
      if (d.toast && d.toast.startsWith("restore:")) { const ref = d.toast.slice(8); const e = entryFor(ref); if (e) e.retired = false; await put("ans-r" + hex4(), C.restoreAnswer(ref)); S.toast = null; return paintAll(); }
      // draw
      const dr = D();
      if (d.sub) { dr.sub = d.sub; return paintAll(); }
      if (d.style) { dr.style = d.style; return paintAll(); }
      if (d.n) { dr.n = Math.min(4, Math.max(1, dr.n + +d.n)); return paintAll(); }
      if (d.openRef) { S.selected = d.openRef; S.tab = "library"; S.q = ""; S.sheet = true; return paintAll(); }
      if (t.id === "reflib") { dr.refOpen = !dr.refOpen; return paintAll(); }
      if (d.addref) { dr.refs = dr.refs.includes(d.addref) ? dr.refs.filter((r) => r !== d.addref) : dr.refs.concat(d.addref).slice(0, 3); return paintAll(); }
      if (d.unref) { dr.refs = dr.refs.filter((r) => r !== d.unref); return paintAll(); }
      if (t.id === "draw") {
        if (askConfirmThen("draw", { n: dr.n })) return;
        return fileDraw(null);
      }
      if (d.approve) { await put("ans-" + d.approve, C.approveAnswer()); const r = reqById(d.approve); if (r) { r.state = "queued"; } dr.reqId = d.approve; S.tab = "draw"; S.reqCard = null; return paintAll(); }
      if (d.dismiss) { await put("ans-" + d.dismiss, C.discardAnswer()); S.reqCard = null; return paintAll(); }
      if (t.id === "closeres") { dr.reqId = null; dr.keep = null; dr.redo = false; return paintAll(); }
      if (t.id === "again") { dr.reqId = null; return paintAll(); }
      if (d.cand) { if (dr.keep) { dr.keep.n = +d.cand; dr.force = false; } return paintAll(); }
      if (d.kl) { dr.keep.lang = d.kl; return paintAll(); }
      if (d.kdel !== undefined) { const l = dr.keep.lang; dr.keep.keywords[l].splice(+d.kdel, 1); return paintAll(); }
      if (t.id === "redo") { dr.redo = !dr.redo; return paintAll(); }
      if (t.id === "redogo") { const r = reqById(dr.reqId); await put("ans-" + r.id, { ...C.redoAnswer(dr.note), n: dr.keep.n }); dr.redo = false; dr.note = ""; dr.keep = null; return paintAll(); }
      if (t.id === "discard") { const r = reqById(dr.reqId); await put("ans-" + r.id, C.discardAnswer()); dr.reqId = null; dr.keep = null; return paintAll(); }
      if (t.id === "keep") {
        const r = reqById(dr.reqId); const k = dr.keep;
        const kid = C.keepId(k.name, takenIds(r.style || dr.style));
        const body = C.keepAnswer({ n: k.n, id: kid.id, name: k.name, group: k.group, keywords: k.keywords, force: dr.force });
        if (await put("ans-" + r.id, body)) { r.state = "ready"; toast("Keeping…"); }
        return;
      }
      if (t.id === "useit") {
        const r = reqById(dr.reqId); const req = activeReq();
        if (r && r.kept && req) { S.tab = "library"; await useRef(r.kept.ref); }
        return;
      }
      if (t.id === "openlib") { const r = reqById(dr.reqId); if (r && r.kept) { S.selected = r.kept.ref; S.tab = "library"; S.q = ""; S.sheet = true; paintAll(); } return; }
      // requests
      const rr = t.closest("[data-rreq]");
      if (rr) {
        const r = reqById(rr.dataset.rreq);
        if (!r) return;
        if (r.state === "awaiting-approval" || C.billedRestart(r) || el.clientWidth < 600) { S.reqCard = r.id; return paintAll(); }
        return openRequest(r);
      }
      if (d.openReq) return openRequest(reqById(d.openReq));
    });

    function openRequest(r) {
      if (!r) return;
      S.reqCard = null;
      if (r.kind === "pick") { route0 = { tab: "library", request: r, wanted: r.id }; setRoute(route0); }
      else { D().reqId = r.id; D().keep = null; fillForm(r); S.tab = "draw"; }
      paintAll();
    }

    el.addEventListener("input", (ev) => {
      const t = ev.target; const dr = D();
      if (t.id === "q") { S.q = t.value; S.shortlist = false; S.shown = PAGE; S.similar = null; return paintLibrary($("view")); }
      if (t.id === "grp") return;
      if (t.id === "subject") { dr.subject = t.value; const n = el.querySelector("#near"); if (n) n.innerHTML = nearHtml(dr.subject); el.querySelector("#nameprev").innerHTML = namePrevHtml(); return syncDrawButton(); }
      if (t.id === "english") { dr.english = t.value; const p = el.querySelector("#nameprev .idprev"); if (p) { const f = el.querySelector("#english"); const keepPos = t.selectionStart; el.querySelector("#nameprev").innerHTML = namePrevHtml(); const nf = el.querySelector("#english"); nf.focus(); nf.setSelectionRange?.(keepPos, keepPos); } return syncDrawButton(); }
      if (t.id === "refq") { dr.refQ = t.value; const keepPos = t.selectionStart; const form = el.querySelector("#form"); form.innerHTML = formHtml(); const nf = el.querySelector("#refq"); nf.focus(); nf.setSelectionRange?.(keepPos, keepPos); return; }
      if (t.id === "kname" && dr.keep) { dr.keep.name = t.value; return refreshKeep("kname"); }
      if (t.id === "kgroup" && dr.keep) { dr.keep.group = t.value; return; }
      if (t.id === "note") { dr.note = t.value; return; }
      if (t.id === "b-reason") { S.reason = t.value; return; }
    });
    function hoverBar(ev) {
      const g = ev.target.closest && ev.target.closest(".b-bar");
      if (!g || S.tab !== "budget") return;
      S.hover = +g.dataset.bi; drawChart();
    }
    el.addEventListener("mouseover", hoverBar);
    el.addEventListener("focusin", hoverBar);
    window.addEventListener("keydown", (ev) => {
      if (ev.key !== "Escape") return;
      if (S.dlg) { S.dlg = null; return paintAll(); }
      if (S.bsheet) { S.bsheet = false; paintAll(); }
    });
    el.addEventListener("change", async (ev) => {
      const t = ev.target; const dr = D();
      if (t.id === "grp") { S.group = t.value; S.shown = PAGE; return paintAll(); }
      if (t.id === "force") { dr.force = t.checked; return paintAll(); }
      if (t.id === "refup" || t.id === "addup") {
        const f = t.files && t.files[0]; if (!f) return;
        try {
          const up = await api.pasteImage(f);
          const path = up.path || up.file || "";
          if (t.id === "refup") { dr.refs = dr.refs.concat("upload:" + path).slice(0, 3); return paintAll(); }
          await addPicture(path, f.name);
        } catch (e) { toast("Upload failed: " + e.message); }
      }
    });
    el.addEventListener("keydown", (ev) => {
      const t = ev.target;
      if (t.id === "kadd" && (ev.key === "Enter" || ev.key === ",")) {
        ev.preventDefault();
        const w = t.value.trim().replace(/,$/, "");
        const k = D().keep; if (!w || !k) return;
        (k.keywords[k.lang] = k.keywords[k.lang] || []).push(w);
        paintAll(); const n = el.querySelector("#kadd"); if (n) n.focus();
      }
      if (ev.key === "Enter" && t.id === "q") t.blur();
    });
    async function addPicture(path, name) {
      const id = "r-" + hex4();
      const body = { id, proto: C.PROTO, kind: "add", state: "queued", approved: "page", from: "page", text: name || "picture", upload: path, created: new Date().toISOString() };
      if (await put("req-" + id, body)) { const dr = D(); dr.reqId = id; dr.sub = "words"; dr.keep = null; paintAll(); }
    }
    const drop = (on) => (ev) => { if (ev.target.closest && ev.target.closest("#drop")) { ev.preventDefault(); D().drag = on; el.querySelector("#drop") && el.querySelector("#drop").classList.toggle("over", on); } };
    el.addEventListener("dragover", drop(true));
    el.addEventListener("dragleave", drop(false));
    el.addEventListener("drop", async (ev) => {
      if (!ev.target.closest || !ev.target.closest("#drop")) return;
      ev.preventDefault(); D().drag = false;
      const f = ev.dataTransfer && ev.dataTransfer.files[0]; if (!f) return;
      try { const up = await api.pasteImage(f); await addPicture(up.path || up.file || "", f.name); } catch (e) { toast("Upload failed: " + e.message); }
    });
    function syncDrawButton() {
      const dr = D(); const b = el.querySelector("#draw"); if (!b) return;
      const needEn = C.needsEnglishName(dr.subject);
      const ok = dr.subject.trim() && C.keepId(needEn ? dr.english : dr.subject, takenIds(dr.style)).id && !drawBlocked();
      b.disabled = !ok;
    }
    function refreshKeep(focusId) {
      const pos = el.querySelector("#" + focusId).selectionStart;
      paintAll();
      const n = el.querySelector("#" + focusId); if (n) { n.focus(); n.setSelectionRange?.(pos, pos); }
    }
    window.addEventListener("hashchange", () => { setRoute(C.route(location.hash, S.requests)); paintAll(); });

    // ---- start ------------------------------------------------------------------------------
    (async function init() {
      paintAll();
      try { S.items = await api.fetchJSON("items"); } catch (_) { S.items = {}; }
      derive();
      setRoute(C.route(location.hash, S.requests));
      paintAll();
      await loadLibrary();
      wc.init({ root: el, onDelta: (d) => { if (d.kind === "item" && !d.initial) refetchSoon(); } });
      const hasHash = /[#&][rdk]=/.test(location.hash || "") || /^#?(b|budget)(&|$)/.test(location.hash || "");
      if (!hasHash) setRoute(C.route("", S.requests));
      paintAll();
    })();

    window.__icons = { state: S, core: C, paintAll, setRoute: (h) => { setRoute(C.route(h, S.requests)); paintAll(); } };
  }

  boot();
})();
