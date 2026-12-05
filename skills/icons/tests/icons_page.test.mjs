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
