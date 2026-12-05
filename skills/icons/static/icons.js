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
      paintHeader();
      paintBanners();
      paintView();
      paintToast();
      el.classList.toggle("sheet", S.sheet && S.tab === "library");
    }

    function paintHeader() {
      const open = openReqs().length;
      const tab = (id, icon, word) => `<button class="tab" role="tab" data-tab="${id}" aria-selected="${S.tab === id}" aria-label="${word}${id === "requests" && open ? `, ${open} open` : ""}">${I(icon)}<span class="w">${word}</span>${id === "requests" && open ? `<span class="badge">${open}</span>` : ""}</button>`;
      const chips = C.headerChips(S.status, S.lib && S.lib.library).map((c) => {
        if (c.kind === "test") return `<span class="chip test keep" title="${E(c.text)}">${I("alert")}<span class="w">${E(c.text)}</span></span>`;
        const keep = c.dot ? " keep" : "";
        return `<span class="chip ${c.kind === "plain" ? "" : c.kind}${keep}">${c.dot ? '<span class="dot"></span>' : ""}<span class="${c.dot ? "w" : ""}">${E(c.text)}</span></span>`;
      }).join("");
      $("hdr").innerHTML = `<header class="top"><div class="brand"><span class="mark">${I("spark")}</span><span class="w">Icons</span></div>
        <nav class="tabs" role="tablist">${tab("library", "grid", "Library")}${tab("draw", "pencil", "Draw")}${tab("requests", "list", "Requests")}</nav>
        <div class="chips">${chips}</div></header>`;
    }

    function paintBanners() {
      const list = C.banners(S.status, S.requests, pageHash);
      $("ban").innerHTML = list.map((b, i) => {
        const act = b.action === "push" ? `<button class="btn" data-act="push">Push</button>`
          : b.action === "reload" ? `<button class="btn" data-act="reload">Reload</button>`
          : b.action === "open-approvals" ? `<button class="btn" data-act="approvals">Open</button>` : "";
        const copy = b.copy ? `<code>${E(b.copy)}</code><button class="btn" data-act="copy" data-text="${E(b.copy)}">${I("copy")}<span class="w">Copy</span></button>` : "";
        const lines = b.lines && b.lines.length ? `<pre class="lines">${E(b.lines.join("\n"))}</pre>` : "";
        return `<div class="ban ${b.tone}" role="status" data-ban="${i}">${I("alert")}<span class="bt">${E(b.text)}</span>${copy}${act}${lines}</div>`;
      }).join("");
    }

    function paintView() {
      const v = $("view");
      const key = S.tab;
      if (v.dataset.tab !== key) { v.dataset.tab = key; v.innerHTML = ""; }
      if (key === "library") paintLibrary(v);
      else if (key === "draw") paintDraw(v);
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
        const draw = !s.ref && hits === 0 ? `<button class="dr" data-draw="${E(s.key)}">Draw it...</button>` : `<span class="dr off">.</span>`;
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
      if (s.key === false && s.draw !== "fake") return "no key on " + (s.home || "main");
      if (s.cap && s.today + D().n > s.cap) return `${s.today} of ${s.cap} images used today`;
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
        <div class="drawrow"><button class="btn primary big" id="draw" ${d.subject.trim() && nameOk && !blocked ? "" : "disabled"}>${I("pencil")}<span>Draw ${d.n}</span></button>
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
      const off = (per && per.today + r.n > per.cap) || (s.cap && s.today + r.n > s.cap) || s.worker === false || (s.key === false && s.draw !== "fake");
      const usd = C.estimateUsd(r.n || 4, s.measured ? s.per_image : null);
      return `<div class="askcard" data-askcard="${E(r.id)}"><h3>${E(r.text || "")} <span class="chip">${E(r.style || "")}</span></h3>
        <dl class="facts"><dt>asked by</dt><dd>${E(r.from || "")}</dd><dt>request</dt><dd class="m">${E(r.id)}</dd><dt>cost</dt><dd>${r.n || 4} images, ${C.isFakeDraw(s, r) ? E(C.TEST_CHIP) : C.money(usd, s.measured ? s.per_image : null)}</dd><dt>for</dt><dd>${E(r.for || "")}</dd></dl>
        ${per ? `<span class="why ${per.today >= per.cap ? "warn" : ""}">from ${E(r.from)}: ${per.today} of ${per.cap} images today</span>` : ""}
        <div class="acts"><button class="btn primary" data-approve="${E(r.id)}" ${off ? "disabled" : ""}>${I("pencil")}<span>Draw ${r.n || 4}</span></button><button class="btn" data-dismiss="${E(r.id)}">Dismiss</button></div></div>`;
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
      if (!form.dataset.sig || form.dataset.sig !== JSON.stringify([d.sub, d.style, d.n, d.refs, d.refOpen, drawBlocked(), S.lib && S.lib.catalog.length, S.status && [S.status.today, S.status.cap, S.status.month_images]])) {
        const keep = document.activeElement && form.contains(document.activeElement) ? document.activeElement.id : "";
        const pos = keep && document.activeElement.selectionStart;
        form.innerHTML = formHtml();
        form.dataset.sig = JSON.stringify([d.sub, d.style, d.n, d.refs, d.refOpen, drawBlocked(), S.lib && S.lib.catalog.length, S.status && [S.status.today, S.status.cap, S.status.month_images]]);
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
      const row = C.requestRow(r);
      return `<div class="askcard"><h3>${E(row.for)}</h3><dl class="facts"><dt>request</dt><dd class="m">${E(r.id)}</dd><dt>kind</dt><dd>${E(row.kind)}</dd><dt>from</dt><dd>${E(row.from)}</dd><dt>state</dt><dd><span class="st ${row.tone}">${E(row.state)}</span></dd><dt>age</dt><dd>${E(row.age)}</dd></dl>
        <div class="acts"><button class="btn primary" data-open-req="${E(r.id)}">Open</button></div></div>`;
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

    el.addEventListener("click", async (ev) => {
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
        const id = "r-" + hex4();
        const needEn = C.needsEnglishName(dr.subject);
        const body = C.drawRequest({ subject: dr.subject, style: dr.style, n: dr.n, refs: dr.refs, english: needEn ? dr.english : "" }, id);
        if (await put("req-" + id, body)) { dr.reqId = id; dr.keep = null; paintAll(); }
        return;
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
        if (r.state === "awaiting-approval" || el.clientWidth < 600) { S.reqCard = r.id; return paintAll(); }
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
      const hasHash = /[#&][rdk]=/.test(location.hash || "");
      if (!hasHash) setRoute(C.route("", S.requests));
      paintAll();
    })();

    window.__icons = { state: S, core: C, paintAll, setRoute: (h) => { setRoute(C.route(h, S.requests)); paintAll(); } };
  }

  boot();
})();
