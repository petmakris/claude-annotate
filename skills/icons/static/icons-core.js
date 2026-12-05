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

  // ---- status, chips and banners (S8) ---------------------------------------------------------

  /** `status` item (written by the worker): everything the header says. */
  function headerChips(status, lib) {
    const s = status || {};
    const chips = [];
    const version = s.version || (lib && lib.version);
    if (version) chips.push({ kind: "mono", text: version });
    if (s.home) chips.push({ kind: "plain", text: s.home });
    chips.push(s.worker === false ? { kind: "bad", dot: true, text: "worker down" } : s.worker ? { kind: "ok", dot: true, text: "worker" } : { kind: "plain", text: "worker ?" });
    // The fake backend (the free test stand-in) draws without a key; its chip stays on a phone too.
    if (s.draw === "fake") chips.push({ kind: "test", keep: true, text: TEST_CHIP });
    else if (s.key === false) chips.push({ kind: "warn", text: "no key" });
    else if (s.key) chips.push({ kind: "plain", text: "key ok" });
    if (s.cap) chips.push({ kind: s.today >= s.cap ? "warn" : "plain", text: `${s.today || 0} of ${s.cap} today` });
    return chips;
  }

  /**
   * Banners under the header, most urgent first. Each is `{tone, text, action?, copy?}`.
   * `pageHash` is the hash this page was loaded with; `status.page_hash` is the code on main.
   */
  function banners(status, requests, pageHash) {
    const s = status || {};
    const out = [];
    const waiting = requests.filter((r) => r.state === "queued" || r.state === "working").length;
    if (s.worker === false) out.push({ tone: "bad", text: `Worker is down on ${s.home || "main"}. ${waiting} request${waiting === 1 ? "" : "s"} wait.`, copy: "icons doctor" });
    if (s.key === false && s.draw !== "fake") out.push({ tone: "warn", text: `No Gemini key on ${s.home || "main"}. Drawing is off. Browsing works.` });
    if (s.cap && s.today >= s.cap) out.push({ tone: "warn", text: `Today's limit is used: ${s.today} of ${s.cap} images.` });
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
    const tone = /^(no key|\d+ of \d+ images)/.test(e) || / is a test drawing /.test(e) ? "warn" : "bad";
    return { tone, text: e };
  }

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
  };
  root.IconsCore = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
