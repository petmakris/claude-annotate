// The picker page's logic with no DOM: the search scorer, the request and
// status models, the answers the page writes, and the checks that decide which
// buttons are on. It runs in the page (a classic script that sets
// globalThis.IconsCore) and under node (module.exports), so
// tests/icons_page.test.mjs can run it without a browser.
//
// The scorer is the same one the CLI runs (design 16.10): one golden file
// asserts both. A change to a score or a word list is a change to that file.
(function (root) {
  "use strict";

  // ---- the scorer -----------------------------------------------------------------------------

  /** The library's families, best first: the order of equal results. */
  const FAMILIES = ["Gemini glossy", "Gemini clay", "Fluent 3D", "Noto 3D", "Noto flat"];
  const SCORE = { name: 10, namePrefix: 8, keyword: 6, keywordPrefix: 4, typo: 2 };
  /** A typo is forgiven only in a word of this many letters: in a shorter one it is another word. */
  const TYPO_MIN_LETTERS = 5;
  const LANGS = ["en", "el", "es", "fr", "it"];

  /** Lower-case words without accents: "Ρολόι χειρός" is `ρολοι`, `χειροσ`. */
  function words(text) {
    return String(text).normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().replace(/ς/g, "σ")
      .split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  }

  const FILLER = new Set(words(
    "the and for with that this some something what από για και που ένα μια κάτι una uno con que para por los las algo les des une avec pour qui sur quelque chose per che della del qualcosa"));

  /** One letter added, left out, changed, or swapped with the next. */
  function oneEditAway(a, b) {
    if (a === b || Math.abs(a.length - b.length) > 1) return false;
    let i = 0;
    while (i < a.length && a[i] === b[i]) i++;
    const swapped = a[i] === b[i + 1] && a[i + 1] === b[i] && a.slice(i + 2) === b.slice(i + 2);
    return swapped || a.slice(i + 1) === b.slice(i + 1) || a.slice(i) === b.slice(i + 1) || a.slice(i + 1) === b.slice(i);
  }

  function indexPictures(catalog) {
    return catalog.map((picture) => {
      const family = FAMILIES.indexOf(picture.family);
      return {
        picture,
        family: family < 0 ? FAMILIES.length : family,
        name: words(picture.name),
        keywords: Object.values(picture.keywords || {}).flat().map((text) => ({ text, words: words(text) })),
      };
    });
  }

  function scoreWord(word, target, exact, prefix) {
    if (word === target) return exact;
    // One or two letters start too many words to mean anything.
    if (word.length > 2 && target.startsWith(word)) return prefix;
    return target.length >= TYPO_MIN_LETTERS && oneEditAway(word, target) ? SCORE.typo : 0;
  }

  /** Every picture a word of the query matches, best first; equal scores in the families' order. */
  function searchPictures(index, query) {
    const typed = words(query);
    const meaning = typed.filter((w) => !FILLER.has(w));
    const asked = meaning.length ? meaning : typed;
    const found = [];
    for (const { picture, family, name, keywords } of index) {
      let score = 0;
      const matched = new Set();
      for (const word of asked) {
        let best = 0;
        for (const n of name) best = Math.max(best, scoreWord(word, n, SCORE.name, SCORE.namePrefix));
        for (const k of keywords) {
          let hit = 0;
          for (const w of k.words) hit = Math.max(hit, scoreWord(word, w, SCORE.keyword, SCORE.keywordPrefix));
          if (hit) matched.add(k.text);
          best = Math.max(best, hit);
        }
        score += best;
      }
      if (score) found.push({ picture, score, matched: [...matched], family });
    }
    return found.sort((a, b) => b.score - a.score || a.family - b.family)
      .map(({ picture, score, matched }) => ({ picture, score, matched }));
  }

  /** The pictures most like one: those that share its name's words first, then its rarer English keywords. */
  function similarPictures(index, ref, count) {
    const bags = index.map((p) => ({
      ...p,
      bag: new Set([...p.name, ...((p.picture.keywords || {}).en || []).flatMap(words)].filter((w) => w.length > 2 && !FILLER.has(w))),
    }));
    const like = bags.find((p) => p.picture.ref === ref);
    if (!like) return [];
    const seen = new Map();
    for (const { bag } of bags) for (const w of bag) seen.set(w, (seen.get(w) || 0) + 1);
    const rarity = (w) => Math.log(bags.length / (seen.get(w) || 1));
    return bags.filter((p) => p !== like).map((p) => {
      let shared = 0;
      for (const w of p.bag) if (like.bag.has(w)) shared += rarity(w);
      let score = shared / Math.sqrt(8 + p.bag.size);
      for (const w of p.name) if (like.name.includes(w) && like.bag.has(w)) score += rarity(w);
      return { picture: p.picture, family: p.family, score };
    }).filter((p) => p.score > 0).sort((a, b) => b.score - a.score || a.family - b.family)
      .slice(0, count).map((p) => p.picture);
  }

  /** Pictures for the grid: retired ones are hidden, a family and a group narrow, a query ranks. */
  function visiblePictures(index, { query = "", family = "", group = "" } = {}) {
    const live = index.filter((p) => !p.picture.retired);
    const hits = query.trim() ? searchPictures(live, query).map((m) => m.picture) : live.map((p) => p.picture);
    return hits.filter((p) => (!family || p.family === family) && (!group || p.group === group));
  }

  /** The chips' counts: how many of the current query's hits each family holds (family and group ignored). */
  function familyCounts(index, query) {
    const live = index.filter((p) => !p.picture.retired);
    const hits = query.trim() ? searchPictures(live, query).map((m) => m.picture) : live.map((p) => p.picture);
    const counts = { all: hits.length };
    for (const p of hits) counts[p.family] = (counts[p.family] || 0) + 1;
    return counts;
  }

  // ---- ids and names --------------------------------------------------------------------------

  const STOP_ID = new Set(["on", "of", "in", "an", "to", "it"]);

  /** An id from an English name or subject: "a red toolbox with a wrench" is `red-toolbox-wrench`. */
  function idFor(subject) {
    const latin = words(subject).filter((w) => /^[a-z0-9]+$/.test(w) && w.length > 1 && !FILLER.has(w) && !STOP_ID.has(w));
    return latin.slice(0, 3).join("-").slice(0, 40).replace(/-$/, "");
  }

  /** Does the text hold letters outside Latin? Then the id needs an English name. */
  function needsEnglishName(subject) {
    return /[^\u0000-ɏ\s\d\p{P}]/u.test(subject);
  }

  /**
   * The id a Keep would use. `taken` is a Set of the ids already used in every set of that style
   * (an app's `shared-glossy/camera` takes `camera` for glossy). An empty id blocks Keep; a taken
   * one becomes `<id>-2`, `-3`, ...
   */
  function keepId(englishName, taken) {
    const base = idFor(englishName);
    if (!base) return { id: "", why: "English name needed" };
    let id = base;
    for (let n = 2; taken.has(id); n++) id = `${base}-${n}`;
    return { id, why: id === base ? "" : `${base} exists in this style, so this one is ${id}` };
  }

  // ---- money ----------------------------------------------------------------------------------

  const PER_IMAGE_USD = 0.069; // the earlier 512 px number; 1024 px may differ until a draw is measured (design 9.2)

  function estimateUsd(n, measured) {
    const each = measured != null ? measured : PER_IMAGE_USD;
    return Math.round(n * each * 100) / 100;
  }
  function money(usd, measured) {
    return `about $${usd.toFixed(2)}${measured == null ? " (estimate)" : ""}`;
  }

  /** The words of the fake backend: a test drawing costs nothing and is stamped TEST. */
  const TEST_CHIP = "Test drawings, no cost";
  function isFakeDraw(status, req) {
    return !!((req && req.backend === "fake") || (status && status.draw === "fake" && !(req && req.backend)));
  }

  // ---- requests -------------------------------------------------------------------------------

  /** The newest request `proto` this page understands (design 8). */
  const PROTO = 2;
  const OPEN_STATES = ["open", "awaiting-approval", "queued", "working", "ready"];
  const TERMINAL_STATES = ["picked", "kept", "failed", "withdrawn", "expired"];

  /** `{anchor: {body, version}}` (GET items) to a request list, newest first, with the answer beside each. */
  function requestsFrom(items) {
    const out = [];
    for (const [anchor, item] of Object.entries(items || {})) {
      if (!anchor.startsWith("req-")) continue;
      const body = item && item.body ? item.body : item;
      if (!body || typeof body !== "object") continue;
      if (body.kind === "budget") continue; // the worker's answer to a budget action, not a request
      const id = body.id || anchor.slice(4);
      const ans = items["ans-" + id];
      out.push({ ...body, id, answer: ans ? (ans.body || ans) : null });
    }
    return out.sort((a, b) => String(b.created || "").localeCompare(String(a.created || "")));
  }

  const isOpen = (r) => OPEN_STATES.includes(r.state);
  const tooNew = (r) => Number(r.proto || 1) > PROTO;

  /** What the page opens on: `#r=<id>` a slot banner, `#d=<id>` the draw tab, else by how many requests are open. */
  function route(hash, requests) {
    if (/^#?(b|budget)(&|$)/.test(hash || "")) return { tab: "budget", request: null, wanted: null };
    const m = /(?:^|[#&])([rd])=([^&]+)/.exec(hash || "");
    if (m) {
      const id = decodeURIComponent(m[2]);
      const req = requests.find((r) => r.id === id) || null;
      if (m[1] === "d") return { tab: "draw", request: req, wanted: id };
      // A slot banner only for a pick request; anything else is a plain library.
      return { tab: "library", request: req && req.kind === "pick" ? req : null, wanted: id };
    }
    const open = requests.filter(isOpen);
    return { tab: open.length > 1 ? "requests" : "library", request: null, wanted: null };
  }

  /** The slots of a pick request: one per ask, or one per wanted pick when it names none. */
  function slotsOf(req, picks) {
    const asks = req.asks && req.asks.length ? req.asks : Array.from({ length: Math.max(1, req.want || 1) }, (_, i) => String(i + 1));
    return asks.map((ask, i) => ({ key: ask, label: req.asks && req.asks.length ? ask : `pick ${i + 1}`, ref: (picks || {})[ask] || null }));
  }

  /** The line under a banner after `Use`: sent only while a CLI waits; else saved. */
  function sentState(req) {
    if (!req.answer || req.answer.action !== "pick") return null;
    return req.waiting ? "sent" : "saved";
  }

  // ---- the answers the page writes (items `ans-<id>`, `selection`) ----------------------------

  function pickAnswer(req, picks) {
    const chosen = {};
    for (const s of slotsOf(req, picks)) if (s.ref) chosen[s.key] = s.ref;
    return { action: "pick", picks: chosen };
  }
  function selectionItem(ref, now) {
    return { ref, at: new Date(now || Date.now()).toISOString() };
  }
  function approveAnswer() { return { action: "approve" }; }
  function discardAnswer() { return { action: "discard" }; }
  function redoAnswer(note) { return { action: "redo", note: String(note || "").trim() }; }
  function keepAnswer(form) {
    return { action: "keep", n: form.n, id: form.id, name: form.name, group: form.group, keywords: form.keywords, ...(form.force ? { force: true } : {}) };
  }
  function retireAnswer(ref, replaceWith) {
    return { action: "retire", ref, ...(replaceWith ? { replace_with: replaceWith } : {}) };
  }
  function restoreAnswer(ref) { return { action: "restore", ref }; }

  /** A draw the page files itself: the press of Draw is the approval (design 3.3). */
  function drawRequest(form, id, now) {
    return {
      id, proto: PROTO, kind: "draw", state: "queued", approved: "page", from: "page",
      text: form.subject.trim(), style: form.style, n: form.n, refs: form.refs || [],
      ...(form.english ? { english: form.english.trim() } : {}),
      created: new Date(now || Date.now()).toISOString(),
    };
  }

  // ---- the draw form --------------------------------------------------------------------------

  /** What stops Keep, in the order the form shows it. Empty means Keep is on. */
  function keepBlockers({ candidate, id, keywords, force }) {
    const out = [];
    if (!candidate) return ["Pick a candidate"];
    if (candidate.flag === "tile" && !force) out.push("This one drew a tile");
    if (!id) out.push("English name needed");
    const missing = LANGS.filter((l) => !(keywords && keywords[l] && keywords[l].length));
    if (missing.length) out.push(`Keywords missing: ${missing.join(", ")}`);
    return out;
  }

  /** Good is 0.58 to 0.79; under 0.30 the model drew a tile or a scene (design 9.3). */
  const CLEAR_TILE = 0.3;
  function clearTone(c) {
    if (c.flag === "tile" || c.clear < CLEAR_TILE) return "bad";
    return c.clear >= 0.58 && c.clear <= 0.79 ? "ok" : "warn";
  }

  // ---- the budget (design 4, 8, 11, 12; golden file static/tests/budget-golden.json) ------------
  //
  // `status.budget` is the worker's decision block (design 8) with two additions this page reads:
  //   limits: [{key, label, used, cap, after, pct, pct_after, level, left, resets, ceiling, unit}]
  //           key is burst.images, day.images, day.usd, month.images, month.usd or source:<name>;
  //           unit is "images" or "usd"; level is ok|warn|confirm|blocked (a source is ok|blocked).
  //   updated_at: when the worker wrote it (ISO), for the "updated 23:50" chip.
  // The page never works out a level or a price: it shows what the block says, and the ui it carries.

  const TONE = { ok: "plain", warn: "amber", confirm: "orange", blocked: "red", off: "red", unreadable: "red", unpriced: "red" };
  const BANNER = { warn: "warn", confirm: "confirm", blocked: "blocked", off: "paused", unreadable: "unreadable", unpriced: "blocked" };
  /** Chip and banner classes of the CSS for each tone. */
  const TONE_CLASS = { plain: "", amber: "warn", orange: "conf", red: "bad" };

  /** The ui rules of one decision: from its own `ui` when it carries one, else worked out from state. */
  function budgetUi(b) {
    if (!b) return { tone: "plain", banner: null, draw_enabled: true, draw_label: "Draw" };
    if (b.ui) return { ...b.ui };
    const st = b.state || "ok";
    const stop = st === "blocked" || st === "off" || st === "unreadable" || st === "unpriced";
    return { tone: TONE[st] || "plain", banner: BANNER[st] || null, draw_enabled: !stop, draw_label: st === "confirm" ? "Draw anyway" : "Draw" };
  }

  /** Is the decision older than its own `valid_until`? Then it counts as unknown (design 12). */
  function budgetStale(b, now) {
    if (!b || !b.valid_until) return false;
    const t = Date.parse(b.valid_until);
    return !!t && (now == null ? Date.now() : now) > t;
  }
  /** The decision the page may act on: none with no block, and none once it is stale. */
  function budgetOf(status, now) {
    const b = status && status.budget;
    return b && !budgetStale(b, now) ? b : null;
  }

  /** "Fri 18 Dec 00:00" from an ISO string, read in the wall clock the string itself carries (no zone maths). */
  const DAYS3 = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const MONTHS3 = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  function wallParts(iso) {
    const m = /^(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d)/.exec(String(iso || ""));
    if (!m) return null;
    const [y, mo, d, h, mi] = m.slice(1).map(Number);
    return { y, mo, d, h, mi, dow: new Date(Date.UTC(y, mo - 1, d)).getUTCDay() };
  }
  const pad2 = (n) => String(n).padStart(2, "0");
  function wallText(iso) {
    const p = wallParts(iso);
    return p ? `${DAYS3[p.dow]} ${p.d} ${MONTHS3[p.mo - 1]} ${pad2(p.h)}:${pad2(p.mi)}` : "";
  }
  function wallClock(iso) {
    const p = wallParts(iso);
    return p ? `${pad2(p.h)}:${pad2(p.mi)}` : "";
  }

  const PAUSE_REQUESTED = "Pause requested. A draw is in flight and will finish; nothing else will start.";
  /** The paused banner: the reason and the end, from the switch (design 12). */
  function pausedText(sw) {
    const s = sw || {};
    const until = s.until ? `, until ${wallText(s.until)}` : "";
    return `Drawing is paused: ${s.reason || "no reason given"}${until}.`;
  }


  /** "in 9 h 55 min", "in 14 days": how long until an instant. */
  function inText(iso, now) {
    const t = Date.parse(iso);
    if (!t) return "";
    const m = Math.max(1, Math.ceil((t - (now == null ? Date.now() : now)) / 60000));
    if (m < 60) return `in ${m} min`;
    if (m < 1440) return `in ${Math.floor(m / 60)} h ${pad2(m % 60)} min`;
    return `in ${Math.round(m / 1440)} days`;
  }
  /** "Thu 17 Dec" from "2026-12-17" (or any ISO string). */
  function dayLabel(iso) {
    const p = wallParts(String(iso).length === 10 ? iso + "T00:00" : iso);
    return p ? `${DAYS3[p.dow]} ${p.d} ${MONTHS3[p.mo - 1]}` : "";
  }
  /** "Today 13:52", "Wed 22:40", "Mon 14 Dec" for a row's time, against today's date string. */
  function whenText(iso, today) {
    const p = wallParts(iso);
    if (!p) return "";
    const day = String(iso).slice(0, 10);
    if (day === today) return `Today ${pad2(p.h)}:${pad2(p.mi)}`;
    return `${DAYS3[p.dow]} ${pad2(p.h)}:${pad2(p.mi)}`;
  }

  const money2 = (v) => `$${Number(v).toFixed(2)}`;
  /** `$25` for a whole cap, `$14.64` for a spend. */
  const moneyCap = (v) => (Number(v) % 1 === 0 ? `$${Number(v)}` : money2(v));
  const limitOf = (b, key) => ((b && b.limits) || []).find((l) => l.key === key) || null;

  /** One chip of the header from a limit: `14 of 40 today`, `$14.64 of $25 month`. */
  function limitChip(b, key, label) {
    const l = limitOf(b, key);
    if (!l) return null;
    const used = l.unit === "usd" ? money2(l.used) : l.used;
    const cap = l.unit === "usd" ? moneyCap(l.cap) : l.cap;
    const tone = l.level === "blocked" ? "bad" : l.level === "confirm" ? "conf" : l.level === "warn" ? "warn" : "plain";
    return { kind: tone, dot: true, keep: true, title: l.label || key, pct: Math.min(100, l.pct || 0), text: `${used} of ${cap} ${label}` };
  }

  /** `status` item (written by the worker): everything the header says. */
  function headerChips(status, lib, now) {
    const s = status || {};
    const chips = [];
    const version = s.version || (lib && lib.version);
    if (version) chips.push({ kind: "mono", text: version });
    if (s.home) chips.push({ kind: "plain", text: s.home });
    chips.push(s.worker === false ? { kind: "bad", dot: true, text: "worker down" } : s.worker ? { kind: "ok", dot: true, text: "worker" } : { kind: "plain", text: "worker ?" });
    const b = s.budget || null;
    if (!b) {
      // The fake backend (the free test stand-in) draws without a key; its chip stays on a phone too.
      if (s.draw === "fake") chips.push({ kind: "test", keep: true, text: TEST_CHIP });
      else if (s.key === false) chips.push({ kind: "warn", text: "no key" });
      else if (s.key) chips.push({ kind: "plain", text: "key ok" });
      if (s.cap) chips.push({ kind: s.today >= s.cap ? "warn" : "plain", text: `${s.today || 0} of ${s.cap} today` });
      return chips;
    }
    const fake = b.backend === "fake";
    const stale = budgetStale(b, now);
    if (s.key === false && !fake) chips.push({ kind: "warn", text: "no key" });
    else if (!fake && b.backend) chips.push({ kind: "plain", text: b.backend });
    if (!stale && ((b.switch && b.switch.on === false) || b.state === "off")) chips.push({ kind: "bad", dot: true, keep: true, text: "Paused" });
    if (stale) chips.push({ kind: "warn", keep: true, text: `updated ${wallClock(b.updated_at || b.valid_until)}` });
    const day = limitChip(b, "day.images", "today");
    const month = limitChip(b, "month.usd", "month");
    const calm = (c) => (stale && c ? { ...c, kind: "plain" } : c);
    if (fake) {
      chips.push({ kind: "test", keep: true, text: "TEST" });
    } else {
      if (day) chips.push(calm(day));
      if (month) chips.push(calm(month));
    }
    return chips;
  }

  /** The one banner the budget wants, or null. `{tone, kind, text, action?}`; stale means none. */
  function budgetBanner(status, now) {
    const b = status && status.budget;
    if (!b || budgetStale(b, now)) return null;
    const sw = b.switch || {};
    if (sw.requested && sw.on !== false && b.state !== "off") return { tone: "warn", kind: "pause-requested", text: PAUSE_REQUESTED, spin: true };
    const kind = budgetUi(b).banner;
    if (!kind) return null;
    if (kind === "paused") return { tone: "bad", kind, text: pausedText(sw), action: "resume" };
    if (kind === "unreadable") return { tone: "bad", kind, text: b.text };
    if (kind === "blocked") {
      const lim = ((b.reasons || [])[0] || {}).limit || "";
      const period = /^month\./.test(lim) ? "month" : /^day\./.test(lim) ? "day" : "";
      return { tone: "bad", kind, text: b.text, ...(period && b.code === "budget_blocked" ? { action: "raise", period, limit: lim } : {}) };
    }
    if (kind === "confirm") return { tone: "conf", kind, text: b.text, action: b.confirm_every_draw ? "ask-off" : "draw-anyway" };
    return { tone: "warn", kind, text: b.text };
  }

  /** The Draw button's state from the decision: stale means on (the worker still decides). */
  function drawState(status, now) {
    const b = budgetOf(status, now);
    const ui = budgetUi(b);
    return { enabled: ui.draw_enabled, label: ui.draw_label, why: ui.draw_enabled ? "" : (b && b.text) || "", state: b ? b.state : null };
  }

  /**
   * Banners under the header, most urgent first. Each is `{tone, text, action?, copy?}`.
   * `pageHash` is the hash this page was loaded with; `status.page_hash` is the code on main.
   */
  function banners(status, requests, pageHash, now) {
    const s = status || {};
    const out = [];
    const waiting = requests.filter((r) => r.state === "queued" || r.state === "working").length;
    if (s.worker === false) out.push({ tone: "bad", text: `Worker is down on ${s.home || "main"}. ${waiting} request${waiting === 1 ? "" : "s"} wait.`, copy: "icons doctor" });
    if (s.key === false && s.draw !== "fake" && !(s.budget && s.budget.backend === "fake")) out.push({ tone: "warn", text: `No Gemini key on ${s.home || "main"}. Drawing is off. Browsing works.` });
    const bb = budgetBanner(s, now);
    if (bb) out.push(bb);
    else if (!s.budget && s.cap && s.today >= s.cap) out.push({ tone: "warn", text: `Today's limit is used: ${s.today} of ${s.cap} images.` });
    if (s.dirty) out.push({ tone: "warn", text: "Library working tree is not clean. New Keeps are off.", lines: s.dirty_lines || [] });
    const up = s.unpushed || null;
    if (up && up.count > 0) {
      const late = up.hours >= (s.unpushed_alert_hours || 24);
      out.push(late
        ? { tone: "warn", text: `A commit has waited to be pushed for ${Math.round(up.hours)} h.`, action: "push" }
        : { tone: "info", text: `${up.count} icon${up.count === 1 ? " is" : "s are"} committed and wait${up.count === 1 ? "s" : ""} to be pushed.`, action: "push" });
    }
    const approvals = requests.filter((r) => r.state === "awaiting-approval").length;
    if (approvals) out.push({ tone: "info", text: `${approvals} draw${approvals === 1 ? "" : "s"} await${approvals === 1 ? "s" : ""} approval.`, action: "open-approvals" });
    if (requests.some(tooNew) || (s.page_hash && pageHash && s.page_hash !== pageHash)) {
      out.push({ tone: "grey", text: "Page is older than the code on main. Reload.", action: "reload" });
    }
    return out;
  }

  /** The words a failed request shows; amber when it is a limit, red otherwise. */
  function failure(req) {
    const e = String(req.error || "");
    if (!e) return null;
    const tone = /^(no key|\d+ of \d+ images|not drawn|drawing is paused)/i.test(e) || / is a test drawing /.test(e) ? "warn" : "bad";
    return { tone, text: e };
  }


  // ---- budget writes: items `ans-<id>` {action: "budget", op, args, at, nonce, from: "page"} (plan 3.1) ----

  const BUDGET_OPS = ["set", "pause", "resume", "extend", "ask-every-time", "refresh", "confirm", "cancel"];
  const UNTILS = [["none", "No end"], ["+2h", "2 hours"], ["tomorrow", "Tomorrow"]];
  const hexN = (n) => Array.from({ length: n }, () => Math.floor(Math.random() * 16).toString(16)).join("");
  /** The id `r-` plus 4 hex, like every id the page makes. */
  const newId = () => "r-" + hexN(4);

  /** `{id, body}` for one budget action; a repeat of the same action gets a new id and nonce, so it is never skipped as handled. */
  function budgetItem(op, args, now) {
    if (!BUDGET_OPS.includes(op)) throw new Error("no budget op " + op);
    return { id: newId(), body: { action: "budget", op, args: args || {}, at: new Date(now || Date.now()).toISOString(), nonce: hexN(6), from: "page" } };
  }

  /** What the worker said about an action: its `req-<id>` of kind budget, or null while it has not answered. */
  function budgetReply(items, id) {
    const it = (items || {})["req-" + id];
    const body = it && (it.body || it);
    return body && body.kind === "budget" ? body : null;
  }

  // ---- the Budget tab's numbers ----------------------------------------------------------------

  const LIMIT_ICON = { "burst.images": "zap", "day.images": "image", "day.usd": "dollar", "month.images": "calendar", "month.usd": "dollar" };
  const LEVEL_WORD = { ok: "ok", warn: "warn", confirm: "confirm", blocked: "blocked" };
  const LEVEL_CLASS = { ok: "ok", warn: "warn", confirm: "conf", blocked: "bad" };
  /** One tap of a stepper, per limit: the unit the CLI's `budget set` takes. */
  const STEP = { "burst.images": 1, "day.images": 5, "day.usd": 0.5, "month.images": 20, "month.usd": 1 };
  const stepOf = (key) => STEP[key] || 1;
  const isSource = (key) => String(key).startsWith("source:");
  /** The key `icons budget set` takes: `source:session` is `source.session`. */
  const setKey = (key) => String(key).replace(/^source:/, "source.");

  /** The limit's value as the page writes it: dollars to the cent. */
  const roundTo = (v, unit) => (unit === "usd" ? Math.round(v * 100) / 100 : Math.round(v));
  const fmtLimit = (l, v) => (l.unit === "usd" ? money2(v) : String(v));

  /**
   * The stepper of a limit card. `locked` is "raising waits for the Google backstop"; the ceiling is
   * shown beside the cap either way. Never above `ceiling`, never below `min`.
   */
  function stepperOf(l, draft, google) {
    const cur = l.cap;
    const val = draft == null ? cur : draft;
    const step = stepOf(l.key);
    const locked = !(google && google.isolated);
    const ceiling = l.ceiling == null ? cur : l.ceiling;
    const top = locked ? cur : ceiling;
    const min = l.unit === "usd" ? step : 1;
    return {
      value: val, shown: fmtLimit(l, val), step, locked, ceiling, held: cur,
      canLower: val - step >= min - 1e-9, canRaise: !locked && val + step <= top + 1e-9,
      lower: roundTo(Math.max(min, val - step), l.unit), raise: roundTo(Math.min(top, val + step), l.unit),
      raising: val > cur + 1e-9,
    };
  }

  /** The day rows' `Raise today`: one confirm tap files `extend` with this much. */
  function extendFor(l) {
    return l.unit === "usd" ? { images: 0, usd: 1 } : { images: 10, usd: 0 };
  }
  function canExtend(l, google) {
    if (!/^day\./.test(l.key) || !(google && google.isolated)) return false;
    const e = extendFor(l);
    const add = l.unit === "usd" ? e.usd : e.images;
    return l.ceiling == null || l.cap + add <= l.ceiling + 1e-9;
  }

  /** The words of the Google footer (design 12, R9). */
  function googleFooter(g) {
    return g && g.isolated
      ? "Dollars are list price before Google's conversion and tax. Google bills in CHF."
      : "Dollars are list price. This key shares a project with Mealy; Google's bill is larger.";
  }

  /** Rules card: `1 <= warn < confirm <= 100`, the same check as the CLI. */
  function percentsValid(warn, confirm) {
    return Number.isInteger(warn) && Number.isInteger(confirm) && warn >= 1 && warn < confirm && confirm <= 100;
  }

  // ---- the confirm dialog (mock-up 02, "Confirm dialogs"): one dialog, three reasons ---------------

  /**
   * What the dialog shows for a decision at confirm level. `seen` is what the yes is bound to
   * (design 7.4): every confirm-level limit and the `after` the person saw.
   */
  function confirmModel(b, n) {
    const r = (b.reasons || []).filter((x) => x.level === "confirm");
    const first = r[0] || (b.reasons || [])[0] || {};
    const lim = limitOf(b, first.limit) || {};
    const req = b.request || {};
    const count = n || req.n || 0;
    const burst = first.limit === "burst.images";
    const every = !!b.confirm_every_draw && !burst && !(b.reasons || []).length;
    const kind = every ? "ask" : burst ? "burst" : "confirm";
    const usd = req.est_usd != null ? money2(req.est_usd) : null;
    const cost = usd ? `about ${usd}` : "";
    const rows = [["This draw", `${count} images${req.model ? ` · ${req.model}${req.size ? ` · ${req.size}` : ""}` : ""}`]];
    if (cost) rows.push(["Cost", req.worst_usd != null && !burst ? `${cost}, at most ${money2(req.worst_usd)} with retries` : cost]);
    return {
      kind, tone: kind === "ask" ? "info" : "conf",
      title: kind === "burst" ? "Going fast" : kind === "ask" ? `Draw ${count} icons?` : "Draw anyway?",
      sub: b.text,
      limit: lim.label || first.limit || "", meter: lim.key ? { used: lim.pct, after: first.pct, ticks: true } : null,
      fromText: first.used_text != null ? first.used_text : String(first.used), afterText: first.after_text != null ? first.after_text : String(first.after),
      capText: lim.cap != null ? fmtLimit(lim, lim.cap) : "",
      rows, cta: `Draw ${count}${usd ? ` · about ${usd}` : ""}`,
      note: kind === "ask" ? "Every real draw asks while this is on. Turn it off on the Budget tab."
        : kind === "burst" ? b.text : "Your yes covers this draw for 15 minutes, and only up to these numbers.",
      seen: r.map((x) => ({ limit: x.limit, after: x.after })),
    };
  }

  /** A draw the page files after the yes of the dialog: bound to what was seen (design 7.4). */
  function confirmedDrawRequest(form, id, model, now) {
    const at = new Date(now || Date.now()).toISOString();
    return { ...drawRequest(form, id, now), confirmed_at: at, seen: model.seen };
  }

  // ---- requests that wait for a person (design 12, Requests tab) ---------------------------------

  /** What an awaiting-approval request offers: Approve (a session's request) or Confirm and Cancel (a parked confirm). */
  function approvalModel(r) {
    const b = r.budget || null;
    const atConfirm = !!b && b.state === "confirm";
    if (r.needs === "confirm") return { mode: "confirm", numbers: b ? b.text : "", level: b ? b.state : null };
    return { mode: "approve", atConfirm, numbers: atConfirm ? b.text : "", level: b ? b.state : null };
  }
  /** A draw cut off by a restart after it was billed: not repeated, the person presses Redo. */
  function billedRestart(r) {
    return r.state === "failed" && (r.code === "recover_billed" || /billed, press Redo/i.test(String(r.error || "")));
  }
  const BILLED_WORDS = "Billed, worker restarted.";

  // ---- the requests table ---------------------------------------------------------------------

  function age(iso, now) {
    const t = Date.parse(iso);
    if (!t) return "";
    const s = Math.max(0, ((now || Date.now()) - t) / 1000);
    if (s < 3600) return `${Math.max(1, Math.round(s / 60))} m`;
    if (s < 86400) return `${Math.round(s / 3600)} h`;
    return `${Math.round(s / 86400)} d`;
  }

  function requestRow(r, now) {
    const forText = r.kind === "draw" ? `${r.text}${r.style ? ` (${r.style})` : ""}` : (r.for || r.text || "");
    const state = r.state === "kept" && r.kept ? `kept: ${r.kept.ref}` : r.state;
    return { id: r.id, kind: r.kind, for: forText, from: r.from || "", state, tone: stateTone(r.state), age: age(r.created, now), waiting: !!r.waiting };
  }
  function stateTone(state) {
    if (["open", "queued", "working", "ready", "awaiting-approval"].includes(state)) return state === "awaiting-approval" ? "warn" : "info";
    if (state === "kept" || state === "picked") return "ok";
    if (state === "failed") return "bad";
    return "dim";
  }

  const api = {
    FAMILIES, LANGS, SCORE, PROTO, OPEN_STATES, TERMINAL_STATES, CLEAR_TILE, PER_IMAGE_USD,
    words, oneEditAway, indexPictures, searchPictures, similarPictures, visiblePictures, familyCounts,
    idFor, needsEnglishName, keepId, estimateUsd, money, TEST_CHIP, isFakeDraw,
    requestsFrom, isOpen, tooNew, route, slotsOf, sentState,
    pickAnswer, selectionItem, approveAnswer, discardAnswer, redoAnswer, keepAnswer, retireAnswer, restoreAnswer, drawRequest,
    keepBlockers, clearTone, headerChips, banners, failure, age, requestRow, stateTone,
    TONE, TONE_CLASS, BANNER, UNTILS, BUDGET_OPS, LIMIT_ICON, LEVEL_WORD, LEVEL_CLASS, PAUSE_REQUESTED, BILLED_WORDS,
    budgetUi, budgetStale, budgetOf, budgetBanner, drawState, wallText, wallClock, pausedText, money2, moneyCap, limitOf, limitChip,
    newId, budgetItem, budgetReply, stepOf, isSource, setKey, stepperOf, extendFor, canExtend, googleFooter, percentsValid, fmtLimit,
    inText, dayLabel, whenText, confirmModel, confirmedDrawRequest, approvalModel, billedRestart,
  };
  root.IconsCore = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
