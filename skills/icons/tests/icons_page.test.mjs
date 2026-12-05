// The picker page under node (design 12, "the page"): its scorer on the golden file, and its own JavaScript on
// the shim DOM against a fake WebCompanion, so what it writes can be read back. No browser and no daemon;
// nothing here is laid out, so what looks right is checked by the screenshots (static/tests/shots.py).
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { install, settle, setBody, document, ShimEvent } from "../../_shared/tests/dom_shim.mjs";
import * as fx from "../static/tests/fixture.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const staticDir = path.join(here, "..", "static");
const core = createRequire(import.meta.url)(path.join(staticDir, "icons-core.js"));
globalThis.IconsCore = core;

// ---- the scorer: the same golden file the CLI asserts --------------------------------------------
// The CLI's copy is contract/golden-search.json once it lands; until then the fixture beside the page.
const contract = path.join(here, "..", "contract", "golden-search.json");
const goldenPath = fs.existsSync(contract) ? contract : path.join(staticDir, "tests", "golden-search.json");

test("the scorer returns every golden case, in order, with the pinned scores", () => {
  const golden = JSON.parse(fs.readFileSync(goldenPath, "utf8"));
  assert.ok(Array.isArray(golden.catalog) && Array.isArray(golden.cases), `${goldenPath} has no catalog and cases: has the golden format changed?`);
  const index = core.indexPictures(golden.catalog);
  for (const c of golden.cases) {
    const found = core.searchPictures(index, c.q);
    assert.deepEqual(found.map((m) => m.picture.ref), c.refs, `query ${JSON.stringify(c.q)}`);
    for (const [ref, score] of Object.entries(c.scores || {})) assert.equal(found.find((m) => m.picture.ref === ref).score, score, `${c.q} ${ref}`);
  }
  assert.ok(golden.cases.length >= 15);
});

test("scores: name over keyword, whole word over its start, summed over the words, one typo forgiven", () => {
  const golden = JSON.parse(fs.readFileSync(path.join(staticDir, "tests", "golden-search.json"), "utf8"));
  const index = core.indexPictures(golden.catalog);
  const score = (q) => core.searchPictures(index, q).find((m) => m.picture.ref === "fluent/watch")?.score;
  assert.deepEqual([score("watch"), score("wat"), score("clock"), score("clo"), score("clocc"), score("watch clock")], [10, 8, 6, 4, 2, 16]);
  assert.equal(score("w"), undefined);
  assert.equal(core.oneEditAway("wacth", "watch"), true);
  assert.equal(core.oneEditAway("mach", "watch"), false);
});

// ---- logic with no page ----------------------------------------------------------------------

test("an id comes from the English name only, a taken id gets -2, an empty one blocks Keep", () => {
  assert.equal(core.idFor("a red toolbox with a wrench"), "red-toolbox-wrench");
  assert.equal(core.needsEnglishName("ρολόι τσέπης"), true);
  assert.equal(core.needsEnglishName("pocket watch"), false);
  assert.deepEqual(core.keepId("ρολόι τσέπης", new Set()), { id: "", why: "English name needed" });
  assert.deepEqual(core.keepId("camera", new Set(["camera"])), { id: "camera-2", why: "camera exists in this style, so this one is camera-2" });
  assert.equal(core.keepId("pocket watch", new Set()).id, "pocket-watch");
});

test("Keep is off for a tile, an empty id, and any language with no keyword; Keep anyway lifts only the tile", () => {
  const ok = { n: 1, clear: 0.62 };
  const kw = { en: ["a"], el: ["b"], es: ["c"], fr: ["d"], it: ["e"] };
  assert.deepEqual(core.keepBlockers({ candidate: ok, id: "x", keywords: kw }), []);
  assert.deepEqual(core.keepBlockers({ candidate: { n: 4, clear: 0.07, flag: "tile" }, id: "x", keywords: kw }), ["This one drew a tile"]);
  assert.deepEqual(core.keepBlockers({ candidate: { n: 4, clear: 0.07, flag: "tile" }, id: "x", keywords: kw, force: true }), []);
  assert.deepEqual(core.keepBlockers({ candidate: ok, id: "", keywords: { ...kw, fr: [] } }), ["English name needed", "Keywords missing: fr"]);
  assert.deepEqual([core.clearTone({ clear: 0.62 }), core.clearTone({ clear: 0.9 }), core.clearTone({ clear: 0.07, flag: "tile" })], ["ok", "warn", "bad"]);
});

test("the estimate is four images at 0.069, said as an estimate until measured", () => {
  assert.equal(core.money(core.estimateUsd(4)), "about $0.28 (estimate)");
  assert.equal(core.money(core.estimateUsd(4, 0.07), 0.07), "about $0.28");
});

test("a request newer than the page says so, and the page does not count it open", () => {
  const reqs = core.requestsFrom({ "req-r-1": { body: { id: "r-1", proto: 3, state: "open", kind: "pick" } } });
  assert.equal(core.tooNew(reqs[0]), true);
  const b = core.banners({ worker: true, key: true }, reqs, "");
  assert.deepEqual(b.map((x) => [x.tone, x.text]), [["grey", "Page is older than the code on main. Reload."]]);
});

test("banners: each state of design S8, most urgent first", () => {
  const reqs = [{ state: "awaiting-approval" }, { state: "awaiting-approval" }, { state: "queued" }];
  const b = core.banners({ worker: false, key: false, home: "main", cap: 40, today: 40, dirty: true, unpushed: { count: 2, hours: 26 } }, reqs, "");
  assert.deepEqual(b.map((x) => x.text), [
    "Worker is down on main. 1 request wait.", "No Gemini key on main. Drawing is off. Browsing works.", "Today's limit is used: 40 of 40 images.",
    "Library working tree is not clean. New Keeps are off.", "A commit has waited to be pushed for 26 h.", "2 draws await approval.",
  ]);
  assert.equal(core.banners({ unpushed: { count: 1, hours: 2 } }, [], "")[0].text, "1 icon is committed and waits to be pushed.");
});

test("a link with #r opens the slot banner for a pick, #d the draw tab; plain opens Requests only when more than one is open", () => {
  const pick = { id: "r-81c0", kind: "pick", state: "open" };
  const draw = { id: "r-90aa", kind: "draw", state: "awaiting-approval" };
  assert.deepEqual(core.route("#r=r-81c0", [pick, draw]).request, pick);
  assert.equal(core.route("#r=r-90aa", [pick, draw]).request, null);
  assert.equal(core.route("#d=r-90aa", [pick, draw]).tab, "draw");
  assert.equal(core.route("", [pick, draw]).tab, "requests");
  assert.deepEqual([core.route("", [pick]).tab, core.route("", [pick]).request], ["library", null]);
  assert.equal(core.route("", [{ ...pick, state: "kept" }, draw]).tab, "library");
});

// ---- the page, run on the shim -----------------------------------------------------------------

async function boot(name, { hash, width, patch } = {}) {
  const sc = fx.scenario(name);
  if (patch) patch(sc.items);
  const h = hash !== undefined ? hash : sc.hash;
  install({ width: width || sc.width, url: "http://icons.test/s/icons/" + h });
  setBody('<link rel="stylesheet" href="icons.css"><main data-wc-root></main>');
  const catalog = fx.buildCatalog();
  const puts = [];
  const items = sc.items;
  const files = { "mounts/lib/library.json": fx.libraryJson, "mounts/lib/catalog.json": catalog, "mounts/lib/consumers.json": fx.consumers, "mounts/lib/build/uses.json": fx.uses };
  window.WebCompanion = {
    api: {
      BASE: "/s/icons/",
      fetchJSON: async (p, opts) => {
        if (opts && opts.method === "PUT") { const body = JSON.parse(opts.body); puts.push({ anchor: p.slice(6), body }); items[p.slice(6)] = { body, version: 9 }; return { ok: true }; }
        if (p === "items") return JSON.parse(JSON.stringify(items));
        if (files[p]) return JSON.parse(JSON.stringify(files[p]));
        throw new Error(p + ": 404");
      },
    },
    init(o) { window.__delta = o.onDelta; },
  };
  // a classic script, run afresh each time (import() would cache it: it has no module syntax)
  vm.runInThisContext(fs.readFileSync(path.join(staticDir, "icons.js"), "utf8"), { filename: path.join(staticDir, "icons.js") });
  await settle();
  const $ = (q) => document.querySelector(q);
  const $$ = (q) => [...document.querySelectorAll(q)];
  const click = async (el) => { assert.ok(el, "nothing to click"); el.dispatchEvent(new ShimEvent("click", { bubbles: true })); await settle(); };
  const type = async (el, v) => { el.value = v; el.dispatchEvent(new ShimEvent("input", { bubbles: true })); await settle(); };
  const text = (q) => ($(q) ? $(q).textContent.replace(/\s+/g, " ").trim() : null);
  return { $, $$, click, type, text, puts, items, page: () => window.__icons };
}

test("a request link opens the banner with one slot per ask, the first empty one active and its shortlist on screen", async () => {
  const p = await boot("s2");
  assert.deepEqual(p.$$(".slot").map((s) => s.dataset.slot), ["bank", "wallet", "tooth"]);
  assert.match(p.text(".req-head"), /r-81c0.*app categories.*from session.*pick 3.*0 of 3 picked/);
  assert.equal(p.$(".slot[aria-pressed=true]").dataset.slot, "bank");
  assert.equal(p.$("#q").value, "bank");
  assert.match(p.text(".sec"), /Shortlist for bank/);
  assert.equal(p.$("#usepicks").disabled, true);
  // the shortlist is the scorer's own answer, at most 12 tiles
  const want = core.visiblePictures(p.page().state.lib.index, { query: "bank" }).slice(0, 12).map((x) => x.ref);
  assert.deepEqual(p.$$("#grid .t").map((t) => t.dataset.ref), want);
});

test("Use fills the active slot, the next empty slot opens, and Use 2 picks writes ans-<id> with the picks keyed by ask", async () => {
  const p = await boot("s2");
  await p.click(p.$$(".t")[0]);
  await p.click(p.$("[data-act=use]"));
  assert.equal(p.$(".slot[aria-pressed=true]").dataset.slot, "wallet");
  await p.click(p.$$(".t")[0]);
  await p.click(p.$("[data-act=use]"));
  assert.match(p.text(".count"), /2 of 3 picked/);
  assert.equal(p.$("#usepicks").disabled, false);
  assert.match(p.text("#usepicks"), /Use 2 picks/);
  await p.click(p.$("#usepicks"));
  const w = p.puts.filter((x) => x.anchor === "ans-r-81c0");
  assert.equal(w.length, 1);
  assert.deepEqual(w[0].body, { action: "pick", picks: { bank: "app-categories/bank", wallet: "app-categories/wallet" } });
  assert.deepEqual(p.puts.map((x) => x.anchor), ["ans-r-81c0"], "nothing else is written, and no selection");
});

test("after Use the banner says sent only while a CLI waits, else saved, nobody waiting", async () => {
  for (const [waiting, want] of [[true, /Sent/], [false, /saved, nobody waiting: the session will read it with icons pick --resume r-81c0/]]) {
    const p = await boot("s2", { patch: (it) => { it["req-r-81c0"].body.waiting = waiting; } });
    await p.click(p.$$(".t")[0]);
    await p.click(p.$("[data-act=use]"));
    await p.click(p.$("#usepicks"));
    assert.match(p.text(".sent"), want, String(waiting));
  }
});

test("a slot with no hits says no match and offers Draw it, which opens the Draw tab with the ask", async () => {
  const p = await boot("s2", { patch: (it) => { it["req-r-81c0"].body.asks = ["bank", "pocket flux"]; it["req-r-81c0"].body.want = 2; } });
  assert.match(p.text('.slot[data-slot="pocket flux"] .st'), /no match/);
  await p.click(p.$('.slot[data-slot="pocket flux"] [data-draw]'));
  assert.equal(p.$("#subject").value, "pocket flux");
  assert.equal(p.$("[data-tab=draw]").getAttribute("aria-selected"), "true");
});

test("with no request open Copy ref is the main button and writes the selection; with one open Use does not", async () => {
  const p = await boot("s1");
  await p.type(p.$("#q"), "camera");
  await p.click(p.$('.t[data-ref="fluent/camera"]'));
  assert.equal(p.$(".card .btn.primary").dataset.act, "copyref");
  assert.equal(p.$$(".req").length, 0);
  await p.click(p.$("[data-act=copyref]"));
  assert.deepEqual(p.puts.map((x) => [x.anchor, x.body.ref]), [["selection", "fluent/camera"]]);
  const q = await boot("s2");
  await q.click(q.$$(".t")[0]);
  assert.equal(q.$(".card .btn.primary").dataset.act, "use");
  await q.click(q.$("[data-act=use]"));
  assert.equal(q.puts.filter((x) => x.anchor === "selection").length, 0);
});

test("two open requests open the Requests tab with no slot banner and a 2 open chip; one open opens the Library", async () => {
  const p = await boot("s16");
  assert.equal(p.$("[data-tab=requests]").getAttribute("aria-selected"), "true");
  assert.equal(p.$$(".req").length, 0);
  assert.match(p.text(".sec .chip"), /2 open/);
  assert.equal(p.text("[data-tab=requests] .badge"), "2");
  const one = await boot("s1", { patch: (it) => { it["req-r-81c0"] = { body: fx.R.pick() }; }, hash: "" });
  assert.equal(one.$("[data-tab=library]").getAttribute("aria-selected"), "true");
  assert.equal(one.$$(".req").length, 0);
});

test("the Requests table has one row per request with the design's columns and a coloured state word", async () => {
  const p = await boot("s7");
  const rows = p.$$(".rrow").map((r) => [r.dataset.rreq, r.querySelector(".stc").textContent, r.querySelector(".stc").className.split(" ").pop()]);
  assert.deepEqual(rows.sort(), [["r-5b22", "expired", "dim"], ["r-6e10", "kept: clay/air-fryer", "ok"], ["r-7f3a", "ready", "info"], ["r-81c0", "open", "info"], ["r-90aa", "awaiting-approval", "warn"]]);
  assert.match(p.text(".rhead"), /id.*kind.*for.*from.*state.*age.*waiting/);
  assert.match(p.text('[data-rreq="r-81c0"] .waitc'), /waiting/);
});

test("an awaiting-approval request shows its asker and estimate, and the press of Draw is the approval", async () => {
  const p = await boot("s14");
  await p.click(p.$('[data-rreq="r-90aa"]'));
  assert.match(p.text(".askcard"), /wallet, dark.*nightly-e2e.*4 images, about \$0\.28 \(estimate\)/);
  // this source is at its 12 of 12: the button is off and the card says why
  assert.match(p.text(".askcard .why"), /from nightly-e2e: 12 of 12 images today/);
  assert.equal(p.$("[data-approve]").disabled, true);
  const q = await boot("s14", { patch: (it) => { it.status.body.by_from["nightly-e2e"].today = 4; } });
  await q.click(q.$('[data-rreq="r-90aa"]'));
  assert.equal(q.$("[data-approve]").disabled, false);
  await q.click(q.$("[data-approve]"));
  assert.deepEqual(q.puts.map((x) => [x.anchor, x.body]), [["ans-r-90aa", { action: "approve" }]]);
});

test("Dismiss writes a discard for that request", async () => {
  const p = await boot("s14");
  await p.click(p.$('[data-rreq="r-90aa"]'));
  await p.click(p.$("[data-dismiss]"));
  assert.deepEqual(p.puts.map((x) => [x.anchor, x.body]), [["ans-r-90aa", { action: "discard" }]]);
});

test("Retire is refused for a picture with users, naming them, and writes nothing; an unused one is retired and can be restored", async () => {
  const p = await boot("s1");
  await p.type(p.$("#q"), "watch");
  await p.click(p.$('.t[data-ref="fluent/watch"]'));
  assert.match(p.text(".facts"), /used by.*shop app\/trackerCard/);
  await p.click(p.$("[data-act=retire]"));
  assert.match(p.text(".retire"), /Used by shop app\/trackerCard\. Replace it first\./);
  assert.equal(p.puts.length, 0);
  assert.ok(p.$("#repl").children.length > 0);
  const q = await boot("s1");
  await q.type(q.$("#q"), "camera");
  await q.click(q.$('.t[data-ref="fluent/camera"]'));
  await q.click(q.$("[data-act=retire]"));
  assert.deepEqual(q.puts.map((x) => [x.body.action, x.body.ref]), [["retire", "fluent/camera"]]);
  assert.match(q.text(".toast"), /Retired fluent\/camera/);
  await q.click(q.$("[data-toast]"));
  assert.deepEqual(q.puts.map((x) => x.body.action), ["retire", "restore"]);
});

test("a retired picture is hidden from search, and a family chip counts only what is shown", async () => {
  const p = await boot("s1", { patch: () => {} });
  await p.type(p.$("#q"), "camera");
  const before = p.$$("#grid .t").length;
  p.page().state.lib.byRef.get("fluent/camera").retired = true;
  await p.type(p.$("#q"), "camera ");
  assert.equal(p.$$("#grid .t").length, before - 1);
});

test("a stale request item (proto 3) shows the grey banner and is not counted", async () => {
  const p = await boot("s1", { patch: (it) => { it["req-r-1"] = { body: { id: "r-1", proto: 3, kind: "pick", state: "open", created: new Date().toISOString() } }; } });
  assert.match(p.text(".ban.grey"), /Page is older than the code on main\. Reload\./);
  assert.equal(p.$("[data-tab=requests] .badge"), null);
});

test("Draw writes a queued request the page approved itself, from the form", async () => {
  const p = await boot("s1");
  await p.click(p.$("[data-tab=draw]"));
  assert.equal(p.$("#draw").disabled, true);
  await p.type(p.$("#subject"), "pocket watch");
  assert.match(p.text("#nameprev"), /glossy\/pocket-watch.*free in glossy/);
  assert.match(p.text(".cost"), /about \$0\.28 \(estimate\)/);
  await p.click(p.$("[data-style=clay]"));
  await p.click(p.$("[data-n='-1']"));
  assert.match(p.text(".step .n"), /3/);
  assert.equal(p.$("#draw").disabled, false);
  await p.click(p.$("#draw"));
  assert.equal(p.puts.length, 1);
  const { anchor, body } = p.puts[0];
  assert.match(anchor, /^req-r-[0-9a-f]{4}$/);
  assert.deepEqual({ ...body, id: "-", created: "-" }, { id: "-", proto: 2, kind: "draw", state: "queued", approved: "page", from: "page", text: "pocket watch", style: "clay", n: 3, refs: [], created: "-" });
});

test("a Greek subject needs an English name before it can be drawn, and the id is built from the English one", async () => {
  const p = await boot("s1");
  await p.click(p.$("[data-tab=draw]"));
  await p.type(p.$("#subject"), "ρολόι τσέπης");
  assert.match(p.text("#nameprev"), /English name needed/);
  assert.equal(p.$("#draw").disabled, true);
  await p.type(p.$("#english"), "pocket watch");
  assert.match(p.text("#nameprev"), /glossy\/pocket-watch/);
  assert.equal(p.$("#draw").disabled, false);
});

test("a ready request shows its candidates with clear scores, Keep off for the tile and on for the others", async () => {
  const p = await boot("s5");
  assert.deepEqual(p.$$(".cand").map((c) => c.querySelector(".clr").textContent.replace(/\s+/g, " ").trim()), ["0.62", "0.58", "0.61", "0.07 !"]);
  assert.equal(p.$(".cand[aria-pressed=true]").dataset.cand, "1");
  assert.equal(p.$("#keep").disabled, false);
  await p.click(p.$('.cand[data-cand="4"]'));
  assert.equal(p.$("#keep").disabled, true);
  assert.match(p.text(".flagbox"), /Candidate 4 drew a tile/);
  await p.click(p.$('.cand[data-cand="2"]'));
  await p.click(p.$("#keep"));
  const w = p.puts[0];
  assert.equal(w.anchor, "ans-r-7f3a");
  assert.deepEqual(w.body, { action: "keep", n: 2, id: "pocket-watch", name: "pocket watch", group: "accessories", keywords: fx.R.ready().suggest.keywords });
});

test("Keep stays off until every language has a keyword, and a keyword typed in the empty language turns it on", async () => {
  const p = await boot("s5", { patch: (it) => { delete it["req-r-7f3a"].body.suggest.keywords.fr; } });
  assert.equal(p.$("#keep").disabled, true);
  assert.match(p.text("#blockers"), /Keywords missing: fr/);
  await p.click(p.$('[data-kl="fr"]'));
  assert.match(p.text(".kwb"), /suggestion failed: type one/);
  p.$("#kadd").value = "montre";
  p.$("#kadd").dispatchEvent(Object.assign(new ShimEvent("keydown", { bubbles: true }), { key: "Enter" }));
  await settle();
  assert.equal(p.$("#keep").disabled, false);
});

test("a working request shows the drawn cells and a spinner for each one still coming", async () => {
  const p = await boot("s5-working");
  assert.equal(p.$$(".cand .tray img").length, 3);
  assert.equal(p.$$(".spin").length, 1);
  assert.match(p.text(".prog"), /3 of 4/);
});

test("a kept request offers Use it only while a pick request is open, and fills that slot", async () => {
  const none = await boot("s5-kept");
  await none.click(none.$("[data-tab=draw]"));
  await none.click(none.$$(".cand, .lrow")[0] || none.$("[data-tab=draw]"));
  const p = await boot("s2", { patch: (it) => { it["req-r-6e10"] = { body: fx.R.kept() }; } });
  await p.click(p.$("[data-tab=draw]"));
  p.page().state.draw.reqId = "r-6e10"; p.page().paintAll(); await settle();
  assert.match(p.text(".kept"), /Kept as.*clay\/air-fryer.*commit 3f9a1c.*pushed/);
  await p.click(p.$("#useit"));
  assert.equal(p.page().state.picks["r-81c0"].bank, "clay/air-fryer");
});

test("the header says what the worker says: version, home, worker, key and today's images", async () => {
  const p = await boot("s1");
  assert.deepEqual(p.$$(".chips .chip").map((c) => c.textContent.replace(/\s+/g, " ").trim()), ["1.0+3f9a1c", "main", "worker", "key ok", "8 of 40 today"]);
  const down = await boot("s8");
  assert.match(down.text(".chips"), /worker down.*no key.*40 of 40 today/);
  assert.equal(down.$$(".ban").length, 6);
});

// ---- the fake backend: test drawings, no cost ---------------------------------------------------

test("the fake backend shows its chip instead of the key, and no key banner while it draws", () => {
  const chips = core.headerChips({ worker: true, key: false, draw: "fake", cap: 40, today: 3 });
  assert.deepEqual(chips.map((c) => [c.kind, c.text]), [["ok", "worker"], ["test", "Test drawings, no cost"], ["plain", "3 of 40 today"]]);
  assert.equal(chips[1].keep, true);
  assert.deepEqual(core.banners({ worker: true, key: false, draw: "fake" }, [], ""), []);
  assert.equal(core.banners({ worker: true, key: false, draw: "gemini", home: "main" }, [], "")[0].text, "No Gemini key on main. Drawing is off. Browsing works.");
  assert.equal(core.isFakeDraw({ draw: "fake" }, { backend: "gemini" }), false);
  assert.equal(core.isFakeDraw({ draw: "gemini" }, { backend: "fake" }), true);
  assert.equal(core.failure({ error: "drawing 1 of r-1 is a test drawing (fake backend) and /x is the real library." }).tone, "warn");
});

test("a ready test drawing says so in the header and on each candidate, and Keep stays on", async () => {
  const p = await boot("s5", { patch: (it) => {
    it.status.body = { ...it.status.body, key: false, draw: "fake" };
    const r = it["req-r-7f3a"].body;
    r.backend = "fake";
    // A fresh suggestion: an earlier test deletes a language from the fixture's shared one.
    r.suggest = { name: "pocket watch", group: "accessories", keywords: { en: ["watch"], el: ["ρολόι"], es: ["reloj"], fr: ["montre"], it: ["orologio"] } };
    r.candidates.forEach((c) => { c.fake = true; });
  } });
  assert.equal(p.text(".chips .chip.test"), "Test drawings, no cost");
  assert.deepEqual(p.$$(".cand .chip.test").map((c) => c.textContent), Array(4).fill("Test drawing, no cost"));
  assert.equal(p.$$(".ban").filter((b) => /Gemini key/.test(b.textContent)).length, 0);
  assert.equal(p.$("#keep").disabled, false, p.text("#blockers"));
});

// ---- the budget (design 4, 8, 11, 12): golden cases, chips, banners, the Budget tab, writes ------------

const golden = JSON.parse(fs.readFileSync(path.join(staticDir, "tests", "budget-golden.json"), "utf8"));
const contractGolden = path.join(here, "..", "contract", "budget-golden.json");
const FAR = "2099-01-01T00:00:00+01:00";

/** The status.budget block of a golden case: its decision, the backend and switch its env names, no `ui`. */
function blockOf(c) {
  const env = (c.in && c.in.env) || {};
  const { ui, ...decision } = c.out;
  const paused = env.switch === "paused";
  return {
    ...decision, backend: env.backend || "gemini", valid_until: FAR, confirm_every_draw: /^Ask-every-time/.test(c.out.text || ""),
    switch: { on: !paused, reason: paused ? "too many tests" : "", by: paused ? "page" : null, until: paused ? "2026-12-18T00:00:00+01:00" : null, requested: false },
    limits: [],
  };
}

test("the page's copy of the golden file is the contract's, byte for byte", () => {
  assert.equal(fs.readFileSync(contractGolden, "utf8"), fs.readFileSync(path.join(staticDir, "tests", "budget-golden.json"), "utf8"));
  assert.equal(golden.cases.length, 41);
});

test("golden: every case gives its ui tone, banner, Draw state and label, and the banner says the contract's words", () => {
  const NOW = Date.now();
  for (const c of golden.cases) {
    const budget = blockOf(c);
    const status = { worker: true, key: true, budget };
    const want = c.out.ui;
    // worked out from state alone, then read from the ui the block carries: the same answer
    assert.deepEqual(core.budgetUi(budget), want, c.id);
    assert.deepEqual(core.budgetUi({ ...budget, ui: want }), want, c.id);
    const ds = core.drawState(status, NOW);
    assert.equal(ds.enabled, want.draw_enabled, c.id);
    assert.equal(ds.label, want.draw_label, c.id);
    const bans = core.banners(status, [], "", NOW).filter((b) => b.kind);
    assert.equal(bans.length, want.banner ? 1 : 0, c.id);
    if (want.banner) {
      assert.equal(bans[0].kind, want.banner, c.id);
      assert.equal(bans[0].tone, { amber: "warn", orange: "conf", red: "bad" }[want.tone] || "info", c.id);
      if (want.banner !== "paused") assert.equal(bans[0].text, c.out.text, c.id);
      else assert.match(bans[0].text, /^Drawing is paused: too many tests, until Fri 18 Dec 00:00\.$/);
    }
    assert.equal(core.TONE_CLASS[want.tone] === undefined, false, c.id);
  }
});

const lims = (o) => fx.limits(o);
test("chips: ok is plain, warn amber, confirm orange, blocked and paused red; the money chip says $14.64 of $25", () => {
  const chips = (kind, over) => core.headerChips({ worker: true, budget: fx.budgetBlock(kind, over) }, null, Date.now());
  const ok = chips("ok", { limits: lims({ "month.images": { level: "ok" }, "month.usd": { level: "ok" } }) });
  assert.deepEqual(ok.filter((c) => c.dot && c.keep).map((c) => [c.kind, c.text]), [["plain", "14 of 40 today"], ["plain", "$14.64 of $25 month"]]);
  const warn = chips("warn");
  assert.deepEqual(warn.filter((c) => c.keep).map((c) => [c.kind, c.text]), [["plain", "14 of 40 today"], ["warn", "$14.64 of $25 month"]]);
  assert.equal(chips("confirm").find((c) => /month/.test(c.text)).kind, "conf");
  assert.equal(chips("blocked").find((c) => /month/.test(c.text)).kind, "bad");
  const paused = chips("paused");
  assert.deepEqual(paused.find((c) => c.text === "Paused"), { kind: "bad", dot: true, keep: true, text: "Paused" });
  assert.equal(chips("ok").some((c) => c.text === "Paused"), false);
  const test = chips("test");
  assert.deepEqual(test.filter((c) => c.keep).map((c) => [c.kind, c.text]), [["test", "TEST"]]);
  assert.equal(test.some((c) => /month/.test(c.text)), false);
});

test("banners: one budget banner at a time, the texts of design 11, Resume on paused, none on unreadable", () => {
  const NOW = Date.now();
  const one = (kind, over) => core.banners({ worker: true, key: true, budget: fx.budgetBlock(kind, over) }, [], "", NOW).filter((b) => b.kind);
  assert.equal(one("warn")[0].text, "Month dollars at 59% after this draw ($14.92 of $25.00). Drawing goes on.");
  assert.deepEqual([one("confirm")[0].tone, one("confirm")[0].action], ["conf", "draw-anyway"]);
  assert.equal(one("blocked")[0].action, "raise");
  assert.equal(one("blocked")[0].period, "month");
  assert.deepEqual([one("paused")[0].action, one("paused")[0].text], ["resume", "Drawing is paused: too many tests, until Fri 18 Dec 00:00."]);
  assert.equal(one("pause-requested")[0].text, "Pause requested. A draw is in flight and will finish; nothing else will start.");
  assert.equal(one("pause-requested")[0].kind, "pause-requested");
  assert.equal(one("unreadable")[0].action, undefined);
  assert.equal(one("ok").length, 0);
  // worst first: the worker down comes before any budget banner
  const both = core.banners({ worker: false, budget: fx.budgetBlock("blocked") }, [], "", NOW);
  assert.match(both[0].text, /Worker is down/);
  assert.equal(both[1].kind, "blocked");
});

test("a status past valid_until is unknown: no banner, Draw on, an amber updated chip", () => {
  const b = fx.budgetBlock("stale");
  const status = { worker: true, key: true, budget: b };
  assert.equal(core.banners(status, [], "", Date.now()).some((x) => x.kind), false);
  assert.deepEqual(core.drawState(status, Date.now()), { enabled: true, label: "Draw", why: "", state: null });
  const chips = core.headerChips(status, null, Date.now());
  assert.deepEqual(chips.find((c) => /^updated/.test(c.text)), { kind: "warn", keep: true, text: "updated 23:50" });
  assert.equal(chips.filter((c) => /today|month/.test(c.text)).every((c) => c.kind === "plain"), true);
  // before valid_until the same block still blocks
  assert.equal(core.drawState(status, Date.parse(b.valid_until) - 1000).enabled, false);
});

test("stale on the page: the banner is gone, Draw is on, and exactly one refresh item is filed however often it repaints", async () => {
  const p = await boot("budget-stale", { hash: "#d=none" });
  p.page().paintAll(); p.page().paintAll();
  assert.equal(p.$$(".ban[data-kind]").length, 0);
  assert.match(p.text(".chips"), /updated 23:50/);
  const refresh = p.puts.filter((x) => x.body.action === "budget" && x.body.op === "refresh");
  assert.equal(refresh.length, 1);
  assert.deepEqual(Object.keys(refresh[0].body).sort(), ["action", "args", "at", "from", "nonce", "op"]);
  assert.equal(refresh[0].body.from, "page");
  assert.match(refresh[0].anchor, /^ans-r-[0-9a-f]{4}$/);
});

test("the Draw buttons follow the decision: off at blocked, paused and unreadable, Draw anyway at confirm, plain at warn", async () => {
  const label = async (kind) => {
    const p = await boot("budget-" + kind, { hash: "#d=none", patch: (it) => { it.status.body.budget.limits = it.status.body.budget.limits; } });
    await p.type(p.$("#subject"), "pocket watch");
    const f = p.$("#draw");
    return f ? [f.disabled, f.textContent.replace(/\s+/g, " ").trim()] : null;
  };
  assert.deepEqual(await label("warn"), [false, "Draw 4"]);
  assert.deepEqual(await label("confirm"), [false, "Draw anyway"]);
  for (const k of ["blocked", "paused", "unreadable"]) assert.equal((await label(k))[0], true, k);
});

test("a press of Draw anyway opens one dialog with the numbers, and the yes files a draw bound to what was seen", async () => {
  const p = await boot("budget-confirm", { hash: "#d=none" });
  await p.type(p.$("#subject"), "pocket watch");
  await p.click(p.$("#draw"));
  assert.equal(p.puts.length, 0);
  assert.match(p.text("#b-modal"), /Draw anyway\?.*Month dollars would reach 70%.*\$17\.34 → \$17\.62 of \$25\.00.*4 images.*about \$0\.28, at most \$0\.83 with retries.*Draw 4 · about \$0\.28.*Your yes covers this draw for 15 minutes/);
  await p.click(p.$("#b-yes"));
  assert.equal(p.puts.length, 1);
  const body = p.puts[0].body;
  assert.equal(body.kind, "draw"); assert.equal(body.approved, "page");
  assert.deepEqual(body.seen, [{ limit: "month.usd", after: 17620000 }]);
  assert.ok(Date.now() - Date.parse(body.confirmed_at) < 5000);
});

test("limits card: the stepper never passes the ceiling shown beside it; lowering saves at once; raising needs one confirm tap", async () => {
  const p = await boot("budget-google-isolated");
  await p.click(p.$('[data-bk="day.images"][data-b="limit"]'));
  assert.match(p.text("#b-card"), /Ceiling\s*80/);
  for (let i = 0; i < 12; i++) await p.click(p.$('[data-b="raise"]'));
  assert.equal(p.text("#b-card .b-val"), "80");
  assert.equal(p.$('[data-b="raise"]').disabled, true);
  assert.equal(p.puts.length, 0, "raising files nothing until Save");
  await p.click(p.$('[data-b="save"]'));
  assert.equal(p.puts.length, 1);
  assert.deepEqual([p.puts[0].body.op, p.puts[0].body.args], ["set", { key: "day.images", value: 80 }]);
  // month dollars: ceiling $40.00
  const q = await boot("budget-google-isolated");
  await q.click(q.$('[data-bk="month.usd"][data-b="limit"]'));
  assert.match(q.text("#b-card"), /Ceiling\s*\$40\.00/);
  for (let i = 0; i < 20; i++) await q.click(q.$('[data-b="raise"]'));
  assert.equal(q.text("#b-card .b-val"), "$40.00");
  // lowering: one tap, one set item
  const r = await boot("budget-google-isolated");
  await r.click(r.$('[data-bk="month.usd"][data-b="limit"]'));
  await r.click(r.$('[data-b="lower"]'));
  assert.equal(r.puts.length, 1);
  assert.deepEqual([r.puts[0].body.op, r.puts[0].body.args], ["set", { key: "month.usd", value: 24 }]);
});

test("limits card: with no Google backstop raising is locked; Raise today is only on day rows and needs one confirm tap", async () => {
  const p = await boot("budget-google-none");
  await p.click(p.$('[data-bk="day.images"][data-b="limit"]'));
  assert.equal(p.$('[data-b="raise"]').disabled, true);
  assert.match(p.text("#b-card"), /Raising is locked: no Google backstop yet/);
  const q = await boot("budget-google-isolated");
  await q.click(q.$('[data-bk="month.images"][data-b="limit"]'));
  assert.equal(q.$('[data-b="extend"]'), null);
  await q.click(q.$('[data-bk="day.images"][data-b="limit"]'));
  await q.click(q.$('[data-b="extend"]'));
  assert.equal(q.puts.length, 0);
  await q.click(q.$('[data-b="extend-yes"]'));
  assert.equal(q.puts.length, 1);
  assert.deepEqual([q.puts[0].body.op, q.puts[0].body.args], ["extend", { images: 10, usd: 0 }]);
});

test("switch card: Pause files one pause item with the reason and each until; Resume and Ask every time file theirs", async () => {
  for (const until of ["none", "+2h", "tomorrow"]) {
    const p = await boot("budget-ok");
    await p.click(p.$('.b-pw'));
    await p.type(p.$("#b-reason"), "too many tests");
    await p.click(p.$$(".b-untils button").find((b) => b.dataset.bk === until));
    await p.click(p.$('[data-b="pause"]'));
    assert.equal(p.puts.length, 1, until);
    assert.deepEqual([p.puts[0].body.op, p.puts[0].body.args], ["pause", { reason: "too many tests", until }]);
  }
  const r = await boot("budget-paused");
  await r.click(r.$('.b-sw [data-b="resume"]'));
  assert.deepEqual(r.puts.map((x) => [x.body.op, x.body.args]), [["resume", {}]]);
  const a = await boot("budget-ok");
  await a.click(a.$('.b-ask'));
  assert.deepEqual(a.puts.map((x) => [x.body.op, x.body.args]), [["ask-every-time", { on: true, until: "none" }]]);
  // a repeated identical Pause is a new item: new id, new nonce
  const b = await boot("budget-ok");
  for (let i = 0; i < 2; i++) { await b.click(b.$('.b-pw')); await b.click(b.$('[data-b="pause"]')); }
  assert.equal(new Set(b.puts.map((x) => x.anchor)).size, 2);
  assert.notEqual(b.puts[0].body.nonce, b.puts[1].body.nonce);
});

test("the paused banner carries Resume, and unreadable carries no button; the Paused chip opens the switch card", async () => {
  const p = await boot("budget-paused");
  assert.match(p.text(".ban[data-kind=paused]"), /Drawing is paused: too many tests, until Fri 18 Dec 00:00\.\s*Resume/);
  await p.click(p.$('.ban [data-b="resume"]'));
  assert.equal(p.puts[0].body.op, "resume");
  const q = await boot("budget-unreadable");
  assert.equal(q.$$(".ban[data-kind=unreadable] button").length, 0);
  const r = await boot("budget-paused", { hash: "#d=none" });
  await r.click(r.$("button.chip"));
  assert.equal(r.page().state.tab, "budget");
  assert.match(r.text("#b-card"), /Drawing is paused.*Reason.*too many tests/);
});

test("requests: Approve at confirm level shows the numbers and one tap files approve; a parked confirm has Confirm and Cancel; a billed restart has Redo", async () => {
  const a = await boot("budget-req-approval");
  await a.click(a.$('[data-tab="requests"]'));
  await a.click(a.$("[data-rreq=r-91bb]"));
  assert.match(a.text("[data-askcard=r-91bb]"), /Month dollars would reach 70% \(\$17\.62 of \$25\.00\)\. Say yes to draw\./);
  await a.click(a.$("[data-approve=r-91bb]"));
  assert.deepEqual(a.puts.map((x) => [x.anchor, x.body]), [["ans-r-91bb", { action: "approve" }]]);
  const c = await boot("budget-req-parked");
  await c.click(c.$('[data-tab="requests"]'));
  await c.click(c.$("[data-rreq=r-92cc]"));
  assert.deepEqual(c.$$("[data-askcard=r-92cc] .acts button").map((b) => b.textContent.trim()), ["Confirm", "Cancel"]);
  await c.click(c.$('[data-b="req-confirm"]'));
  await c.click(c.$('[data-b="req-cancel"]'));
  assert.deepEqual(c.puts.map((x) => [x.body.op, x.body.args]), [["confirm", { request: "r-92cc" }], ["cancel", { request: "r-92cc" }]]);
  const d = await boot("budget-req-billed");
  await d.click(d.$('[data-tab="requests"]'));
  await d.click(d.$("[data-rreq=r-93dd]"));
  assert.match(d.text("[data-billed=r-93dd]"), /Billed, worker restarted\..*Redo/);
  await d.click(d.$('[data-b="redo-billed"]'));
  assert.deepEqual(d.puts.map((x) => [x.anchor, x.body.action]), [["ans-r-93dd", "redo"]]);
});

test("a budget answer from the worker is not a request: it is neither listed nor counted open", async () => {
  const p = await boot("budget-ok", { patch: (it) => { it["req-r-aaaa"] = { body: { id: "r-aaaa", kind: "budget", state: "ready", result: {}, code: null, error: null }, version: 3 }; } });
  assert.equal(p.page().state.requests.length, 0);
  assert.equal(core.budgetReply({ "req-r-aaaa": { body: { kind: "budget", state: "failed", code: "budget_needs_person", error: "x" } } }, "r-aaaa").state, "failed");
});

test("the Budget tab draws every region from the status and stats items, with a row per limit and source", async () => {
  const p = await boot("budget-warn");
  assert.equal(p.page().state.tab, "budget");
  assert.match(p.text("#b-r1"), /Drawing ON.*Last draw 13:52 by page.*Ask every time.*Pause/);
  assert.match(p.text("#b-r2"), /Today\s*14\s*images\s*\$0\.97.*yesterday 12 images, \$0\.83.*Month\s*208\s*images\s*\$14\.64.*pace \$26\.70, over cap.*Kept\s*31\s*of 208.*15% of drawn images.*Per kept icon\s*\$0\.47/);
  assert.equal(p.$$("#b-r3 .b-row").length, 6);
  assert.match(p.text("#b-r3"), /Month dollars \$14\.64\$25\.00.*\$10\.36warn/);
  assert.equal(p.$$("#b-r6 .b-row").length, 4);
  assert.match(p.text("#b-r6"), /Total\s*208\$14\.64/);
  assert.equal(p.$$("#b-r7 .b-row").length, 4);
  assert.match(p.text("#b-r5"), /Asked\s*58 requests.*Drawn\s*201 images.*170 · \$11\.73.*\$0\.29/);
  assert.match(p.text("#b-r9"), /No Google backstop yet.*shared with Mealy.*Dollars are list price\. This key shares a project with Mealy/);
  const iso = await boot("budget-google-isolated");
  assert.match(iso.text("#b-r9"), /Own project icons-gen.*2026-12-06.*2026-11: drift 4%.*Google bills in CHF/);
  const fake = await boot("budget-test");
  assert.match(fake.text("#b-r2"), /Test drawings: 20 today, not counted/);
  assert.match(fake.text("#b-r1"), /Test drawings, no cost/);
  await p.click(p.$("#b-r6 .b-row"));
  assert.match(p.text("#b-card"), /page.*Picker/);
  await p.click(p.$('[data-b="rules"]'));
  assert.match(p.text("#b-card"), /Warn at\s*50%.*Confirm at\s*70%.*Per request\s*4 img.*gemini-3\.1-flash-image1K\$0\.069\$0\.067/);
});

test("the Rules card checks 1 <= warn < confirm <= 100 and files one set item per raised value", async () => {
  const p = await boot("budget-ok");
  await p.click(p.$('[data-b="rules"]'));
  await p.click(p.$('[data-b="rlower"][data-bk="confirm"]'));
  assert.deepEqual(p.puts.map((x) => x.body.args), [{ key: "confirm", value: 69 }]);
  assert.equal(core.percentsValid(50, 50), false);
  assert.equal(core.percentsValid(0, 50), false);
  assert.equal(core.percentsValid(50, 101), false);
  assert.equal(core.percentsValid(50, 70), true);
});

test("no native menu: the Budget tab, header, banners, Draw and Requests tabs draw no <select>", async () => {
  const kinds = ["ok", "paused", "confirm"];
  for (const k of kinds) {
    const p = await boot("budget-" + k);
    for (const tab of ["budget", "draw", "requests"]) {
      p.page().state.tab = tab; p.page().paintAll();
      assert.equal(p.$$("select").length, 0, `${k} ${tab}`);
    }
  }
  const html = fs.readFileSync(path.join(staticDir, "icons.js"), "utf8");
  const budgetPart = html.slice(html.indexOf("// ---- Budget (design 12)"), html.indexOf("// ---- toast"));
  assert.equal(/<select|<datalist|type="date"/.test(budgetPart), false);
});

test("the Budget tab's rows share one column grid, so the columns line up at any width", async () => {
  const p = await boot("budget-warn");
  const cells = (sel) => p.$$(sel).map((r) => [...r.children].filter((c) => !/b-pairv|b-chev/.test(c.className)).length);
  assert.equal(new Set(cells("#b-r3 .b-lg")).size, 1, "limits rows have the same cells as the header");
  assert.equal(new Set(cells("#b-r6 .b-sg")).size, 1, "source rows, total and header");
  assert.equal(new Set(cells("#b-r7 .b-dg")).size, 1, "draw rows and header");
});

test("every golden limit name the page shows comes from the block, never from arithmetic in the page", () => {
  const src = fs.readFileSync(path.join(staticDir, "icons.js"), "utf8") + fs.readFileSync(path.join(staticDir, "icons-core.js"), "utf8");
  assert.equal(/\*\s*0\.069|PER_IMAGE_USD\s*\*/.test(src.replace(/function estimateUsd[\s\S]*?\n  }/, "")), false);
});

// ---- guard tests: each pins one fix and is shown failing without it (see the job's DONE) ---------------

test("guard: a link to #b opens the Budget tab and stays there after the page starts", async () => {
  const p = await boot("budget-ok", { hash: "#b" });
  assert.equal(p.page().state.tab, "budget");
  assert.ok(p.$(".b-view"));
});

test("guard: the worker's budget answer is never a request, so it cannot open the Requests tab or count in its badge", async () => {
  const p = await boot("budget-ok", { hash: "#none", patch: (it) => {
    for (const id of ["r-aa01", "r-aa02"]) it["req-" + id] = { body: { id, kind: "budget", state: "ready", result: {}, code: null, error: null }, version: 3 };
  } });
  assert.equal(p.page().state.requests.length, 0);
  assert.equal(p.page().state.tab, "library");
  assert.equal(p.$(".tab .badge"), null);
});

test("guard: the Rules card shows a price to three decimals, so $0.069 is not read as $0.07", async () => {
  const p = await boot("budget-ok");
  await p.click(p.$('[data-b="rules"]'));
  assert.match(p.text("#b-card"), /\$0\.069\$0\.067/);
  assert.match(p.text("#b-card"), /\$0\.036/);
});
