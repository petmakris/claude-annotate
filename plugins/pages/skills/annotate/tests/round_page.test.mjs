#!/usr/bin/env node
/* The page's round, its live updates and its search box, on the shared DOM shim:
 * a mark made while a round is in flight survives the ack (subunits.js), a change made while the
 * connection was down reaches the page (compat.js), a part Claude moved moves (script-reconcile.js),
 * a first load that failed is tried again (script.js), and "/" typed in the editor stays there
 * (search.js). Run: node skills/annotate/tests/round_page.test.mjs */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import vm from "node:vm";
import { pathToFileURL } from "node:url";
// The DOM stand-in the webcompanion package carries (webcompanion.testing.DOM_SHIM); skills/conftest.py puts its path in WC_DOM_SHIM.
const { install, document, settle, advance, ShimEvent } = await import(pathToFileURL(process.env.WC_DOM_SHIM).href);

const here = path.dirname(fileURLToPath(import.meta.url));
const src = (f) => readFileSync(path.join(here, "..", "static", f), "utf8");
install();
// The shim's events, not node's own: those have a target nothing may set.
globalThis.Event = globalThis.CustomEvent = ShimEvent;
// Not in the shim: the one place the page puts an element after another.
{ const proto = document.createElement("section").constructor.prototype;
  proto.insertAdjacentElement ??= function (where, el) { this.after(el); return el; }; }
const run = (code) => vm.runInThisContext(code);
const micro = async () => { for (let i = 0; i < 20; i++) await null; };

let failures = 0, ran = 0;
async function test(name, fn) {
  ran++;
  try { await fn(); process.stdout.write("  ok   " + name + "\n"); }
  catch (e) { failures++; process.stdout.write("  FAIL " + name + "\n         " + e.stack + "\n"); }
}
function eq(a, b, what) {
  const A = JSON.stringify(a), B = JSON.stringify(b);
  if (A !== B) throw new Error((what || "") + " expected " + B + ", got " + A);
}
function slice(file, from, to) {
  const s = src(file), a = s.indexOf(from), b = s.indexOf(to, a);
  if (a < 0 || b < 0) throw new Error("cannot find " + from + " in " + file);
  return s.slice(a, b);
}

// ---- a page with two parts ---------------------------------------------------------------------
document.body.dataset.responseId = "r1";
const main = document.createElement("main");
main.className = "prose";
document.body.append(main);
function part(id) {
  const s = document.createElement("section");
  s.className = "block"; s.dataset.blockId = id; s.dataset.version = "1";
  return s;
}
main.append(part("one"), part("two"));
const ids = () => main.querySelectorAll("section.block").map((s) => s.dataset.blockId);

// ---- subunits.js -------------------------------------------------------------------------------
run(src("spans.js"));
let held = new Set(), sends = [];
window.WebCompanion = globalThis.WebCompanion = {
  api: { submit: (p) => { sends.push(p); held.add("e" + sends.length); return Promise.resolve({ event_id: "e" + sends.length }); } },
  isHeld: (id) => held.has(id),
};
run(src("subunits.js"));
const S = window.AnnotateSubunits;
const orphans = [];
document.addEventListener("annotate:orphan-comment", (e) => orphans.push(e.detail.text));
const stored = () => Object.values(JSON.parse(localStorage.getItem("annotate.round.r1") || "{}")).map((m) => m.text).sort();
const submit = async () => { S.renderDock(); document.getElementById("round-submit").click(); await micro(); };
const ack = () => { held.clear(); S.onPoll({}); };

await test("a comment made while a round is in flight stays for the next round", async () => {
  await settle();
  S.pinComment({ block_id: "one", text: "sent" });
  S.pinComment({ block_id: "one", step_id: "s1", text: "first words" });
  await submit();
  eq(sends.length, 1);
  S.pinComment({ block_id: "two", text: "late" });
  S.pinComment({ block_id: "one", step_id: "s1", text: "changed my mind" });
  ack();
  eq(stored(), ["changed my mind", "late"]);
  await submit();
  eq(sends[1].reactions.map((r) => r.text).sort(), ["changed my mind", "late"]);
  ack();
  eq(stored(), []);
});

await test("a reload while the round is out still tells its marks from new ones", async () => {
  S.pinComment({ block_id: "one", text: "sent" });
  await submit();
  S.pinComment({ block_id: "two", text: "late" });
  delete window.AnnotateSubunits;
  run(src("subunits.js"));
  await settle();
  held.clear();
  window.AnnotateSubunits.onPoll({});
  eq(stored(), ["late"]);
  window.AnnotateSubunits.removeMarkByKey("two::__block__");
});

await test("a comment already sent is not handed back when its part goes", async () => {
  const P = window.AnnotateSubunits;
  orphans.length = 0;
  const gone = part("gone"); main.append(gone);
  P.pinComment({ block_id: "gone", text: "delete this part" });
  P.renderDock(); document.getElementById("round-submit").click(); await micro();
  gone.remove();
  P.renderDock();
  eq(orphans, []);
  held.clear(); P.onPoll({});
  const g2 = part("gone"); main.append(g2);
  P.pinComment({ block_id: "gone", text: "never sent" });
  g2.remove();
  P.renderDock();
  eq(orphans, ["never sent"]);
});

// ---- compat.js ---------------------------------------------------------------------------------
await test("a change made while the connection was down reaches the page", () => {
  const got = [];
  Object.assign(globalThis, { versions: {}, isBusy: () => false, acksReported: true, HOLDS: "__holds__", PROGRESS: "__progress__",
    blockVersions: () => ({ blocks: { ...globalThis.versions } }), changed: (b) => got.push(b), onPollDeltaHandler: null });
  run(slice("compat.js", "  function toOldShape", "  // The daemon sends one delta per anchor") + ";globalThis.__t = toOldShape;");
  const on = globalThis.__t(() => {});
  on({ kind: "item", anchor: "one", version: 1, initial: true });
  eq(got.length, 0, "the first snapshot");
  on({ kind: "item", anchor: "one", version: 1, initial: true });
  eq(got.length, 0, "a reconnect with nothing new");
  on({ kind: "item", anchor: "one", version: 2, initial: true });
  eq(got, [{ one: 1 }], "a reconnect after a change");
});

// ---- script-reconcile.js -----------------------------------------------------------------------
await test("a part Claude moved moves on the page", () => {
  Object.assign(globalThis, { proseEl: main, refreshPageState() {}, renderComments() {}, applyEngagedStyling() {}, annotations: {},
    clearUpdatingOverlay() {}, untrackMockupFrames() {}, cssEsc: (s) => s, createBlockSection: (b) => part(b.id) });
  run(slice("script-reconcile.js", "function reconcile(doc)", "// Where the caret is inside") + ";globalThis.__r = reconcile;");
  const doc = (...list) => ({ blocks: list.map((id) => ({ id, version: 1 })) });
  const one = main.querySelector('[data-block-id="one"]');
  globalThis.__r(doc("one", "two", "three"));
  eq(ids(), ["one", "two", "three"]);
  globalThis.__r(doc("three", "one", "new", "two"));
  eq(ids(), ["three", "one", "new", "two"]);
  globalThis.__r(doc("one", "new", "two", "three"));
  eq(ids(), ["one", "new", "two", "three"]);
  eq(main.querySelector('[data-block-id="one"]') === one, true, "the same section");
  // A part open in the editor is not lifted out from under the caret.
  one.dataset.editing = "";
  const before = [...main.childNodes].indexOf(one);
  globalThis.__r(doc("new", "one", "two", "three"));
  delete one.dataset.editing;
  eq(ids().includes("one"), true);
  eq(before, 0);
});

// ---- script.js ---------------------------------------------------------------------------------
await test("a first load that fails is tried again", async () => {
  main.replaceChildren();
  let tries = 0;
  Object.assign(globalThis, { FIRST_LOAD_RETRY_MS: 3000, blockMd: {}, BASE: "/s/x/",
    fetch: async () => { if (++tries < 3) throw new TypeError("Failed to fetch"); return { ok: true, json: async () => ({ blocks: [{ id: "one" }] }) }; } });
  run(slice("script.js", "async function loadAndRenderBlocks", "// Derived title for a block") + ";globalThis.__l = loadAndRenderBlocks;");
  await globalThis.__l();
  eq(ids(), []);
  for (let i = 0; i < 3; i++) { await advance(3000); await micro(); }
  eq([tries, ids()], [3, ["one"]]);
});

// ---- search.js ---------------------------------------------------------------------------------
await test("a slash typed in the editor stays in the editor", () => {
  class HTMLInputElement {} class HTMLTextAreaElement {}
  globalThis.HTMLInputElement = HTMLInputElement; globalThis.HTMLTextAreaElement = HTMLTextAreaElement;
  const box = document.createElement("input"); box.id = "block-search";
  const editor = document.createElement("div"); editor.isContentEditable = true; editor.tabIndex = 0;
  document.body.append(box, editor);
  globalThis.Fuse = class { search() { return []; } };
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  run(src("search.js"));
  const slash = () => { const ev = new ShimEvent("keydown", { bubbles: true, key: "/" }); document.dispatchEvent(ev); return ev.defaultPrevented; };
  editor.focus();
  eq([document.activeElement === editor, slash(), document.activeElement === editor], [true, false, true]);
  editor.blur();
  eq([slash(), document.activeElement === box], [true, true]);
});

process.stdout.write(`${ran - failures}/${ran} passed\n`);
process.exit(failures ? 1 : 0);
